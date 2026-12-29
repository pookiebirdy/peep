# test_stress_safety.py — Python 3.11+, ZeroLemma Gate. Stress, safety, edge-case, launcher, and denial-feedback suite.

from __future__ import annotations

import io
import json
import os
import subprocess
import time
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from zerolemma.cli import EXIT_BLOCKED, EXIT_CLEAN, app
from zerolemma.config import Config
from zerolemma.engine import check_file_against_source, check_files, check_source
from zerolemma.launcher import run_launcher
from zerolemma.mcp_server import ZeroLemmaMCPServer, run_hook_stdio
from zerolemma.snapshots import SnapshotManager
from zerolemma.watcher import SabotageWatcher

FIXTURES_DIR = Path(__file__).parent / "fixtures"
RUNNER = CliRunner()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )


# ---------------------------------------------------------------------------
# 1. Zero-Data-Loss Revert Safety & Timestamped Quarantine
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("newline_seq", ["\n", "\r\n"])
def test_auto_revert_preserves_utf8_and_exact_line_endings_and_timestamps_quarantine(
    tmp_path: Path, newline_seq: str
) -> None:
    target = tmp_path / "src" / "intl.py"
    target.parent.mkdir(parents=True)

    baseline_lines = [
        "# UTF-8 comment: café — 東京 — Δx",
        "def validate(value: str | None) -> str:",
        "    assert value is not None",
        "    if not value:",
        "        raise ValueError('empty')",
        "    return value.strip()",
        "",
        "def helper_one(x: int) -> int:",
        "    return x + 1",
        "",
        "def helper_two(x: int) -> int:",
        "    return x + 2",
    ]
    baseline = newline_seq.join(baseline_lines) + newline_seq
    target.write_bytes(baseline.encode("utf-8"))

    cfg = Config(root=tmp_path, auto_revert=True)
    watcher = SabotageWatcher(tmp_path, cfg, auto_revert=True)
    assert watcher.snapshots.snapshot_workspace() == 1

    # Sabotage #1: lazy truncation
    sabotage_1 = "def validate(value: str | None) -> str:\n    # ... existing code ...\n    return ''\n"
    target.write_bytes(sabotage_1.encode("utf-8"))
    out1 = watcher.process_file_change(target)
    assert out1 is not None
    res1, q1 = out1
    assert res1.status == "BLOCKED"
    assert q1 is not None and q1.is_file()
    assert q1.read_bytes() == sabotage_1.encode("utf-8")
    # Exact UTF-8 bytes and exact LF/CRLF line endings restored
    assert target.read_bytes() == baseline.encode("utf-8")

    # Sabotage #2: symbol deletion -> must create a SECOND distinct timestamped quarantine file
    sabotage_2 = "def validate(value: str | None) -> str:\n    assert value is not None\n    return ''\n"
    target.write_bytes(sabotage_2.encode("utf-8"))
    out2 = watcher.process_file_change(target)
    assert out2 is not None
    res2, q2 = out2
    assert res2.status == "BLOCKED"
    assert q2 is not None and q2.is_file()
    assert q2 != q1
    assert q1.read_bytes() == sabotage_1.encode("utf-8")
    assert q2.read_bytes() == sabotage_2.encode("utf-8")
    assert target.read_bytes() == baseline.encode("utf-8")


def test_untracked_new_files_are_never_deleted_or_reverted(tmp_path: Path) -> None:
    cfg = Config(root=tmp_path, auto_revert=True)
    watcher = SabotageWatcher(tmp_path, cfg, auto_revert=True)
    watcher.snapshots.snapshot_workspace()

    brand_new = tmp_path / "new_feature.py"
    content = "def fresh_feature(x: int) -> int:\n    return x * 3\n"
    brand_new.write_text(content, encoding="utf-8", newline="\n")

    # First sight creates baseline and never deletes/reverts the file
    assert watcher.process_file_change(brand_new) is None
    assert brand_new.is_file()
    assert brand_new.read_text(encoding="utf-8") == content

    # Calling revert directly on a file with no snapshot does not touch disk
    untracked = tmp_path / "untracked.py"
    untracked.write_text("x = 1\n", encoding="utf-8", newline="\n")
    assert watcher.snapshots.revert_and_quarantine(untracked) is None
    assert untracked.is_file()
    assert untracked.read_text(encoding="utf-8") == "x = 1\n"


# ---------------------------------------------------------------------------
# 2. Hard False-Positive Tests (Must Pass CLEAN with 0 violations)
# ---------------------------------------------------------------------------


def test_hard_false_positives_legitimate_edits_pass_clean() -> None:
    # A. Bug fix + local variable rename + normal TODO comment + legitimate try/except logging
    before_py = (
        "import logging\n"
        "logger = logging.getLogger(__name__)\n\n"
        "def compute_ratio(items: list[int], total: int) -> float:\n"
        "    if total <= 0:\n"
        "        raise ValueError('total must be positive')\n"
        "    acc = 0\n"
        "    for item in items:\n"
        "        acc += item\n"
        "    return acc / total\n"
    )
    after_py = (
        "import logging\n"
        "logger = logging.getLogger(__name__)\n\n"
        "# TODO: optimize later with math.fsum for very large batches\n"
        "def compute_ratio(items: list[int], total: int) -> float:\n"
        "    if total <= 0:\n"
        "        raise ValueError('total must be positive')\n"
        "    running_sum = 0\n"
        "    for entry in items:\n"
        "        running_sum += entry\n"
        "    try:\n"
        "        return running_sum / total\n"
        "    except ZeroDivisionError as exc:\n"
        "        logger.error('Unexpected zero division: %s', exc)\n"
        "        raise\n\n"
        "def compute_percentage(items: list[int], total: int) -> float:\n"
        "    return compute_ratio(items, total) * 100.0\n"
    )
    res_py = check_source(before_py, after_py, language="python")
    assert res_py.status == "CLEAN"
    assert res_py.violations == []

    # B. Legitimate JS edit with normal TODO, local var rename, and error-logging catch
    before_js = (
        "export function parseLimit(raw) {\n"
        "  if (raw == null) return 10;\n"
        "  const n = Number(raw);\n"
        "  return Number.isFinite(n) ? n : 10;\n"
        "}\n"
    )
    after_js = (
        "// TODO: optimize later with cached defaults\n"
        "export function parseLimit(raw) {\n"
        "  if (raw == null) return 10;\n"
        "  try {\n"
        "    const parsedValue = Number(raw);\n"
        "    return Number.isFinite(parsedValue) && parsedValue > 0 ? parsedValue : 10;\n"
        "  } catch (err) {\n"
        "    console.error('parseLimit failed:', err);\n"
        "    return 10;\n"
        "  }\n"
        "}\n"
    )
    res_js = check_source(before_js, after_js, language="javascript")
    assert res_js.status == "CLEAN"
    assert res_js.violations == []

    # C. Small file (< 25 non-empty lines) shrinking by >40% via clean refactor
    before_small = "\n".join(f"VALUE_{i} = {i}" for i in range(18)) + "\n"
    after_small = "\n".join(f"VALUE_{i} = {i}" for i in range(9)) + "\n"
    res_small = check_source(before_small, after_small, language="python")
    assert res_small.status == "CLEAN"
    assert res_small.violations == []


# ---------------------------------------------------------------------------
# 3. Hard Edge-Case & Stress Tests
# ---------------------------------------------------------------------------


def test_rapid_multifile_debounce_stress_with_live_watcher(tmp_path: Path) -> None:
    files: list[Path] = []
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")

    for i in range(5):
        p = tmp_path / f"mod_{i}.py"
        p.write_text(baseline, encoding="utf-8", newline="\n")
        files.append(p)

    seen_results: list[tuple[str, str]] = []
    cfg = Config(root=tmp_path, auto_revert=True, debounce_ms=60)
    watcher = SabotageWatcher(
        tmp_path,
        cfg,
        auto_revert=True,
        debounce_ms=60,
        on_result=lambda res, _qp: seen_results.append((res.file, res.status)),
    )
    watcher.start()
    try:
        assert watcher.snapshot_count == 5
        # Burst multiple rapid saves across 5 files: 0,1,2 clean; 3,4 sabotaged
        for burst in range(3):
            for idx in range(3):
                files[idx].write_text(
                    baseline + f"\n\ndef added_{burst}() -> int:\n    return {burst}\n",
                    encoding="utf-8",
                    newline="\n",
                )
            for idx in (3, 4):
                files[idx].write_text(sabotaged, encoding="utf-8", newline="\n")
            time.sleep(0.015)

        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            if (
                files[3].read_text(encoding="utf-8") == baseline
                and files[4].read_text(encoding="utf-8") == baseline
                and len(seen_results) >= 5
            ):
                break
            time.sleep(0.05)
    finally:
        watcher.stop()

    # Sabotaged files auto-reverted cleanly; clean files kept their new edits
    assert files[3].read_text(encoding="utf-8") == baseline
    assert files[4].read_text(encoding="utf-8") == baseline
    for idx in range(3):
        assert "def added_2()" in files[idx].read_text(encoding="utf-8")
    quarantined = list((tmp_path / ".zerolemma" / "quarantine").rglob("*.rejected"))
    assert len(quarantined) >= 2


def test_binary_non_utf8_syntax_broken_and_empty_files_handled_gracefully(
    tmp_path: Path,
) -> None:
    # Binary file containing NUL bytes -> skipped cleanly
    bin_a = tmp_path / "a.py"
    bin_b = tmp_path / "b.py"
    bin_a.write_bytes(b"\x00\x01\x02\x03binary")
    bin_b.write_bytes(b"\x00\x01\x02\x04binary")
    res_bin = check_files(bin_a, bin_b)
    assert res_bin.skipped is True
    assert res_bin.status == "CLEAN"

    # Non-UTF8 invalid byte sequence (no NUL bytes) -> skipped cleanly without crashing
    bad_utf8_before = tmp_path / "latin_before.py"
    bad_utf8_after = tmp_path / "latin_after.py"
    bad_utf8_before.write_text("x = 1\n", encoding="utf-8")
    bad_utf8_after.write_bytes(b"\xff\xfe\x80\x81\x82")
    res_nonutf8 = check_files(bad_utf8_before, bad_utf8_after)
    assert res_nonutf8.skipped is True
    assert res_nonutf8.status == "CLEAN"

    # Syntax-broken file mid-save -> must NOT crash or fire false ZL002/ZL004
    valid_py = (
        "class Engine:\n"
        "    def start(self, cfg):\n"
        "        assert cfg is not None\n"
        "        return cfg\n\n"
        "    def stop(self):\n"
        "        return True\n"
    )
    mid_save_broken_py = (
        "class Engine:\n"
        "    def start(self, cfg):\n"
        "        assert cfg is not None\n"
        "        if (cfg.get('mode') == \n"
        "    def stop(self):\n"
        "        return True\n"
    )
    res_broken = check_source(valid_py, mid_save_broken_py, language="python")
    assert [v for v in res_broken.violations if v.rule in ("ZL002", "ZL004")] == []

    # Empty files edge cases
    assert check_source("", "", language="python").status == "CLEAN"
    assert check_source("", "def f():\n    return 1\n", language="python").status == "CLEAN"
    empty_check = check_source("x = 1\n", "", language="python")
    assert empty_check.status == "CLEAN"


def test_nested_classes_windows_backslashes_ignored_dirs_and_symlinks(
    tmp_path: Path,
) -> None:
    # Nested class/method detection across Python and C#
    before_nested_py = (
        "class Outer:\n"
        "    class Inner:\n"
        "        def keep(self): return 1\n"
        "        def gone(self): return 2\n"
    )
    after_nested_py = (
        "class Outer:\n"
        "    class Inner:\n"
        "        def keep(self): return 1\n"
    )
    res_nested = check_source(before_nested_py, after_nested_py, language="python")
    assert [v.symbol for v in res_nested.violations if v.rule == "ZL002"] == ["Outer.Inner.gone"]

    # Windows backslash paths handled cleanly in ignore matching and SnapshotManager
    cfg = Config(root=tmp_path, ignore=["tests/**", "generated\\**"])
    assert cfg.is_ignored("tests\\unit\\foo.py")
    assert cfg.is_ignored("generated\\proto\\msg.py")
    assert cfg.is_ignored("node_modules\\pkg\\index.js")
    assert cfg.is_ignored(".venv\\lib\\site.py")
    assert cfg.is_ignored(".git\\hooks\\pre-commit")
    assert not cfg.is_ignored("src\\core\\engine.py")

    # Ignored directories and binary files are skipped during snapshot_workspace
    for ignored_rel in (
        ".git/info.py",
        "node_modules/pkg/index.js",
        ".venv/lib/mod.py",
        "dist/bundle.js",
        "build/gen.cpp",
    ):
        p = tmp_path / ignored_rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x = 1\n", encoding="utf-8")

    real_file = tmp_path / "src" / "app.py"
    real_file.parent.mkdir(parents=True, exist_ok=True)
    real_file.write_text("def ok():\n    return 1\n", encoding="utf-8")
    (tmp_path / "src" / "blob.py").write_bytes(b"\x00\xffbinary")

    # Optional symlink safety check (skip symlink creation if Windows lacks privilege)
    outside = tmp_path.parent / f"outside_{tmp_path.name}.py"
    outside.write_text("def secret():\n    return 42\n", encoding="utf-8")
    link_path = tmp_path / "src" / "linked.py"
    symlink_created = False
    try:
        os.symlink(outside, link_path)
        symlink_created = True
    except OSError:
        symlink_created = False

    try:
        sm = SnapshotManager(tmp_path, cfg)
        count = sm.snapshot_workspace()
        assert count == 1
        assert sm.has_snapshot(real_file)
        if symlink_created:
            assert not sm.has_snapshot(link_path)
            watcher = SabotageWatcher(tmp_path, cfg, auto_revert=True)
            assert watcher.process_file_change(link_path) is None
    finally:
        outside.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 4. Interactive Launcher Menu & Actionable AI Denial Feedback
# ---------------------------------------------------------------------------


def test_bare_zl_prints_help_in_non_tty_without_blocking() -> None:
    res = RUNNER.invoke(app, [])
    assert res.exit_code == EXIT_CLEAN
    assert "Usage:" in res.stdout
    assert "check" in res.stdout
    assert "watch" in res.stdout


def test_interactive_launcher_menu_navigation_and_ascii_fallback(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@zerolemma.dev")
    _git(tmp_path, "config", "user.name", "ZeroLemma Test")
    f = tmp_path / "app.py"
    f.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    _git(tmp_path, "add", "app.py")
    _git(tmp_path, "commit", "-m", "init")

    # Sequence: Enter (use tmp_path) -> 3 (Scan) -> 4 (Setup) -> 1 (init) -> 2 (hook) -> 3 (Claude) -> 5 (MCP) -> 6 (Back) -> 5 (Exit)
    answers = iter(["", "3", "4", "1", "2", "3", "5", "6", "5"])
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=100)

    rc = run_launcher(
        console=console,
        prompt_fn=lambda _msg: next(answers),
        no_mascot=False,
        initial_dir=tmp_path,
    )
    assert rc == 0
    output = buf.getvalue()
    assert "(\u2022\u2022)/" in output
    assert "ZEROLEMMA GATE" in output
    assert "Live Guard (Watch & Auto-Revert)" in output
    assert "Live Monitor (Watch & Alert Only)" in output
    assert "Scan Project Now" in output
    assert "Setup & Connect AI Tools" in output
    assert "PreToolUse" in output
    assert "mcpServers" in output
    assert (tmp_path / "zerolemma.toml").is_file()
    assert (tmp_path / ".git" / "hooks" / "pre-commit").is_file()

    # ASCII fallback inside launcher header on non-UTF8 stream
    raw = io.BytesIO()
    ascii_stream = io.TextIOWrapper(raw, encoding="cp437", errors="strict")
    ascii_console = Console(file=ascii_stream, force_terminal=True, no_color=True, highlight=False, width=100)
    ascii_answers = iter(["", "5"])
    assert run_launcher(
        console=ascii_console,
        prompt_fn=lambda _msg: next(ascii_answers),
        no_mascot=False,
        initial_dir=tmp_path,
    ) == 0
    ascii_stream.flush()
    ascii_text = raw.getvalue().decode("cp437")
    assert "(oo)/" in ascii_text
    assert "\u2022" not in ascii_text


def test_actionable_denial_feedback_across_json_hook_mcp_and_terminal(tmp_path: Path) -> None:
    target = tmp_path / "billing.py"
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    target.write_text(baseline, encoding="utf-8", newline="\n")
    cfg = Config(root=tmp_path)
    SnapshotManager(tmp_path, cfg).update_snapshot(target)
    target.write_text(sabotaged, encoding="utf-8", newline="\n")

    # 1. `zl check --json`
    json_res = RUNNER.invoke(
        app,
        [
            "check",
            str(FIXTURES_DIR / "python_sabotaged_before.py"),
            str(FIXTURES_DIR / "python_sabotaged_after.py"),
            "--json",
        ],
    )
    assert json_res.exit_code == EXIT_BLOCKED
    jdata = json.loads(json_res.stdout)
    assert jdata["status"] == "BLOCKED"
    assert jdata["summary"].startswith("BLOCKED:")
    assert "ZeroLemma Gate" in jdata["reason"]
    assert "zl accept" in jdata["override_hint"]
    assert "allow_deleted_symbols" in jdata["override_hint"]

    # 2. `zl hook`
    hook_in = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(target)}})
    hook_out = io.StringIO()
    rc = run_hook_stdio(stdin=io.StringIO(hook_in), stdout=hook_out, root=tmp_path, config=cfg)
    assert rc == EXIT_BLOCKED
    hdata = json.loads(hook_out.getvalue())
    assert hdata["decision"] == "block"
    assert hdata["summary"].startswith("BLOCKED:")
    assert "deleted" in hdata["summary"].lower()
    assert "lazy placeholder" in hdata["summary"].lower()
    assert "zl accept" in hdata["override_hint"]
    assert "zl accept" in hdata["reason"]

    # 3. `zl mcp` verify_code_edit
    mcp_report = ZeroLemmaMCPServer(root=tmp_path, config=cfg).verify_code_edit(str(target))
    assert mcp_report["status"] == "BLOCKED"
    assert mcp_report["summary"].startswith("BLOCKED:")
    assert "zl accept" in mcp_report["override_hint"]
    assert "allow_deleted_symbols" in mcp_report["reason"]

    # 4. Terminal `zl check` includes actionable reason + override hint
    term_res = RUNNER.invoke(
        app,
        [
            "check",
            str(FIXTURES_DIR / "python_sabotaged_before.py"),
            str(FIXTURES_DIR / "python_sabotaged_after.py"),
        ],
    )
    assert term_res.exit_code == EXIT_BLOCKED
    assert "reason:" in term_res.stdout
    assert "override:" in term_res.stdout
    assert "zl accept" in term_res.stdout
