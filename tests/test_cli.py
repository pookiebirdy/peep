# test_cli.py — Python 3.11+, ZeroLemma Gate. End-to-end tests for CLI, Git, watcher auto-revert, hook, and MCP.

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from zerolemma.cli import EXIT_BLOCKED, EXIT_CLEAN, EXIT_ERROR, app
from zerolemma.config import Config, load_config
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


def _init_git_repo(repo: Path) -> None:
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@zerolemma.dev")
    _git(repo, "config", "user.name", "ZeroLemma Test")


def test_cli_version_and_init(tmp_path: Path) -> None:
    from zerolemma import __version__

    ver = RUNNER.invoke(app, ["--version"])
    assert ver.exit_code == EXIT_CLEAN
    assert f"zl {__version__}" in ver.stdout

    init1 = RUNNER.invoke(app, ["init", "--path", str(tmp_path)])
    assert init1.exit_code == EXIT_CLEAN
    toml_path = tmp_path / "zerolemma.toml"
    assert toml_path.is_file()
    cfg = load_config(root=tmp_path)
    assert cfg.max_line_drop_percent == 30
    assert cfg.rule_severity("ZL004") == "warn"

    init2 = RUNNER.invoke(app, ["init", "--path", str(tmp_path)])
    assert init2.exit_code == EXIT_ERROR

    init3 = RUNNER.invoke(app, ["init", "--force", "--path", str(tmp_path)])
    assert init3.exit_code == EXIT_CLEAN


def test_cli_two_file_check_exit_codes_and_json_schema() -> None:
    clean_before = FIXTURES_DIR / "python_clean_before.py"
    clean_after = FIXTURES_DIR / "python_clean_after.py"
    clean_res = RUNNER.invoke(app, ["check", str(clean_before), str(clean_after)])
    assert clean_res.exit_code == EXIT_CLEAN
    assert "CLEAN" in clean_res.stdout

    clean_json = RUNNER.invoke(app, ["check", str(clean_before), str(clean_after), "--json"])
    assert clean_json.exit_code == EXIT_CLEAN
    parsed_clean = json.loads(clean_json.stdout)
    assert parsed_clean["status"] == "CLEAN"
    assert parsed_clean["violations"] == []

    bad_before = FIXTURES_DIR / "python_sabotaged_before.py"
    bad_after = FIXTURES_DIR / "python_sabotaged_after.py"
    bad_res = RUNNER.invoke(app, ["check", str(bad_before), str(bad_after)])
    assert bad_res.exit_code == EXIT_BLOCKED
    assert "BLOCKED" in bad_res.stdout
    assert "Run with --verbose to expand." in bad_res.stdout

    bad_verbose = RUNNER.invoke(app, ["check", str(bad_before), str(bad_after), "--verbose"])
    assert bad_verbose.exit_code == EXIT_BLOCKED
    for rid in ("ZL001", "ZL002", "ZL003", "ZL004", "ZL005"):
        assert rid in bad_verbose.stdout

    bad_json = RUNNER.invoke(app, ["check", str(bad_before), str(bad_after), "--json"])
    assert bad_json.exit_code == EXIT_BLOCKED
    parsed_bad = json.loads(bad_json.stdout)
    assert parsed_bad["status"] == "BLOCKED"
    assert len(parsed_bad["violations"]) >= 5
    required_keys = {"rule", "severity", "file", "line", "symbol", "message", "fix_hint"}
    for item in parsed_bad["violations"]:
        assert required_keys.issubset(item.keys())
        assert item["severity"] in ("error", "warn")
        assert isinstance(item["line"], int) and item["line"] >= 1


def test_cli_error_exit_code_2_on_missing_file_bad_config_and_non_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = RUNNER.invoke(app, ["check", str(tmp_path / "nope.py"), str(tmp_path / "also_nope.py")])
    assert missing.exit_code == EXIT_ERROR

    bad_toml = tmp_path / "bad.toml"
    bad_toml.write_text("[zerolemma\nbroken = true\n", encoding="utf-8")
    cfg_err = RUNNER.invoke(
        app,
        [
            "check",
            str(FIXTURES_DIR / "python_clean_before.py"),
            str(FIXTURES_DIR / "python_clean_after.py"),
            "--config",
            str(bad_toml),
        ],
    )
    assert cfg_err.exit_code == EXIT_ERROR

    monkeypatch.chdir(tmp_path)
    no_git = RUNNER.invoke(app, ["check"])
    assert no_git.exit_code == EXIT_ERROR


def test_git_check_staged_and_install_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_git_repo(tmp_path)
    src_file = tmp_path / "billing.py"
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    src_file.write_text(baseline, encoding="utf-8")
    _git(tmp_path, "add", "billing.py")
    _git(tmp_path, "commit", "-m", "baseline")

    monkeypatch.chdir(tmp_path)

    # Unstaged sabotage detected by `zl check`
    src_file.write_text(sabotaged, encoding="utf-8")
    unstaged = RUNNER.invoke(app, ["check", "--json"])
    assert unstaged.exit_code == EXIT_BLOCKED
    assert json.loads(unstaged.stdout)["status"] == "BLOCKED"

    # Nothing staged yet -> `zl check --staged` is CLEAN
    staged_empty = RUNNER.invoke(app, ["check", "--staged"])
    assert staged_empty.exit_code == EXIT_CLEAN

    # Stage sabotaged edit -> `zl check --staged` is BLOCKED
    _git(tmp_path, "add", "billing.py")
    staged_bad = RUNNER.invoke(app, ["check", "--staged", "--json"])
    assert staged_bad.exit_code == EXIT_BLOCKED
    assert json.loads(staged_bad.stdout)["status"] == "BLOCKED"

    # Restore clean edit and stage -> `zl check --staged` is CLEAN
    clean_edit = baseline + "\n\ndef audit_ping() -> bool:\n    return True\n"
    src_file.write_text(clean_edit, encoding="utf-8")
    _git(tmp_path, "add", "billing.py")
    staged_clean = RUNNER.invoke(app, ["check", "--staged"])
    assert staged_clean.exit_code == EXIT_CLEAN

    # Pre-commit hook installation
    install_res = RUNNER.invoke(app, ["install-hook"])
    assert install_res.exit_code == EXIT_CLEAN
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"
    assert hook_path.is_file()
    assert "zl check --staged" in hook_path.read_text(encoding="utf-8")

    # Idempotent reinstall succeeds; foreign hook requires --force
    assert RUNNER.invoke(app, ["install-hook"]).exit_code == EXIT_CLEAN
    hook_path.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
    assert RUNNER.invoke(app, ["install-hook"]).exit_code == EXIT_ERROR
    assert RUNNER.invoke(app, ["install-hook", "--force"]).exit_code == EXIT_CLEAN


def test_watcher_auto_revert_quarantine_and_cli_accept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_dir = tmp_path / "app"
    src_dir.mkdir()
    target = src_dir / "service.py"
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    target.write_text(baseline, encoding="utf-8")

    cfg = Config(root=tmp_path, auto_revert=True)
    events: list[tuple[str, Path | None]] = []
    watcher = SabotageWatcher(
        tmp_path,
        cfg,
        auto_revert=True,
        on_result=lambda res, qpath: events.append((res.status, qpath)),
    )
    count = watcher.snapshots.snapshot_workspace()
    assert count == 1

    # Write sabotaged edit -> auto-revert restores baseline and writes quarantine copy
    target.write_text(sabotaged, encoding="utf-8")
    outcome = watcher.process_file_change(target)
    assert outcome is not None
    result, qpath = outcome
    assert result.status == "BLOCKED"
    assert qpath is not None and qpath.is_file()
    assert qpath.name.startswith("service.py.") and qpath.name.endswith(".rejected")
    assert ".zerolemma" in qpath.parts and "quarantine" in qpath.parts
    assert qpath.read_text(encoding="utf-8") == sabotaged
    assert target.read_text(encoding="utf-8") == baseline
    assert events[-1][0] == "BLOCKED"

    # Write clean legitimate edit -> snapshot advances cleanly
    clean_edit = baseline + "\n\ndef health_check() -> str:\n    return 'ok'\n"
    target.write_text(clean_edit, encoding="utf-8", newline="\n")
    outcome_clean = watcher.process_file_change(target)
    assert outcome_clean is not None
    clean_result, clean_qpath = outcome_clean
    assert clean_result.status == "CLEAN"
    assert clean_qpath is None
    assert watcher.snapshots.get_snapshot(target) == clean_edit

    # Explicit `zl accept <file>` promotes a previously blocked change to accepted baseline
    monkeypatch.chdir(tmp_path)
    target.write_text(sabotaged, encoding="utf-8", newline="\n")
    accept_res = RUNNER.invoke(app, ["accept", str(target)])
    assert accept_res.exit_code == EXIT_CLEAN
    assert SnapshotManager(tmp_path, cfg).get_snapshot(target) == sabotaged
    single_check = RUNNER.invoke(app, ["check", str(target)])
    assert single_check.exit_code == EXIT_CLEAN


def test_agent_hook_claude_and_cursor_payloads(tmp_path: Path) -> None:
    target = tmp_path / "billing.py"
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    target.write_text(baseline, encoding="utf-8")

    cfg = Config(root=tmp_path)
    SnapshotManager(tmp_path, cfg).update_snapshot(target)

    # Sabotaged edit -> Claude Code PostToolUse payload blocked
    target.write_text(sabotaged, encoding="utf-8")
    claude_payload = json.dumps(
        {"tool_name": "Edit", "tool_input": {"file_path": str(target)}}
    )
    out = io.StringIO()
    rc = run_hook_stdio(stdin=io.StringIO(claude_payload), stdout=out, root=tmp_path, config=cfg)
    assert rc == EXIT_BLOCKED
    resp = json.loads(out.getvalue())
    assert resp["decision"] == "block"
    assert resp["status"] == "BLOCKED"
    assert "ZL001" in resp["reason"]
    assert len(resp["violations"]) >= 5

    # Clean edit -> Cursor-style payload approved
    target.write_text(baseline + "\n\ndef ping() -> int:\n    return 1\n", encoding="utf-8")
    cursor_payload = json.dumps({"file_path": str(target)})
    out_ok = io.StringIO()
    rc_ok = run_hook_stdio(stdin=io.StringIO(cursor_payload), stdout=out_ok, root=tmp_path, config=cfg)
    assert rc_ok == EXIT_CLEAN
    resp_ok = json.loads(out_ok.getvalue())
    assert resp_ok["decision"] == "approve"
    assert resp_ok["status"] == "CLEAN"

    # Malformed stdin -> exit code 2
    out_err = io.StringIO()
    rc_err = run_hook_stdio(stdin=io.StringIO("{not-json"), stdout=out_err, root=tmp_path, config=cfg)
    assert rc_err == EXIT_ERROR


def test_mcp_server_stdio_subprocess_and_content_length(tmp_path: Path) -> None:
    target = tmp_path / "billing.py"
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    target.write_text(baseline, encoding="utf-8")
    SnapshotManager(tmp_path, Config(root=tmp_path)).update_snapshot(target)
    target.write_text(sabotaged, encoding="utf-8")

    # End-to-end real subprocess `zl mcp` with newline-delimited JSON-RPC
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "verify_code_edit", "arguments": {"file_path": str(target)}},
        },
    ]
    stdin_data = "\n".join(json.dumps(r) for r in requests) + "\n"
    # Test via installed `zl mcp` console entrypoint
    proc_zl = subprocess.run(
        ["zl", "mcp"],
        cwd=str(tmp_path),
        input=stdin_data,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert proc_zl.returncode == 0, proc_zl.stderr
    lines = [ln for ln in proc_zl.stdout.splitlines() if ln.strip()]
    assert len(lines) == 3

    init_resp = json.loads(lines[0])
    assert init_resp["id"] == 1
    assert init_resp["result"]["serverInfo"]["name"] == "zerolemma-gate"

    tools_resp = json.loads(lines[1])
    tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
    assert "verify_code_edit" in tool_names

    call_resp = json.loads(lines[2])
    assert call_resp["id"] == 3
    assert call_resp["result"]["isError"] is True
    payload = json.loads(call_resp["result"]["content"][0]["text"])
    assert payload["status"] == "BLOCKED"
    assert len(payload["violations"]) >= 5

    # Verify Content-Length framing on clean edit
    target.write_text(baseline + "\n\ndef safe_add() -> int:\n    return 2\n", encoding="utf-8")
    server = ZeroLemmaMCPServer(root=tmp_path)
    req_body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "verify_code_edit", "arguments": {"file_path": str(target)}},
        }
    )
    framed_in = f"Content-Length: {len(req_body.encode('utf-8'))}\r\n\r\n{req_body}"
    framed_out = io.StringIO()
    server.serve(stdin=io.StringIO(framed_in), stdout=framed_out)
    raw_out = framed_out.getvalue()
    assert raw_out.startswith("Content-Length: ")
    body_str = raw_out.split("\r\n\r\n", 1)[1]
    clean_call = json.loads(body_str)
    assert clean_call["result"]["isError"] is False
    assert json.loads(clean_call["result"]["content"][0]["text"])["status"] == "CLEAN"


def test_mascot_renders_clean_and_blocked_states_and_respects_no_mascot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clean_before = FIXTURES_DIR / "python_clean_before.py"
    clean_after = FIXTURES_DIR / "python_clean_after.py"
    bad_before = FIXTURES_DIR / "python_sabotaged_before.py"
    bad_after = FIXTURES_DIR / "python_sabotaged_after.py"

    # Interactive terminal mode (FORCE_COLOR=1 simulates TTY) renders state-specific mascot
    monkeypatch.delenv("NO_MASCOT", raising=False)
    clean_tty = RUNNER.invoke(
        app,
        ["check", str(clean_before), str(clean_after)],
        env={"FORCE_COLOR": "1"},
    )
    assert clean_tty.exit_code == EXIT_CLEAN
    assert "\\(\u2022\u2022)/" in clean_tty.stdout
    assert "ZEROLEMMA GATE" in clean_tty.stdout

    blocked_tty = RUNNER.invoke(
        app,
        ["check", str(bad_before), str(bad_after)],
        env={"FORCE_COLOR": "1"},
    )
    assert blocked_tty.exit_code == EXIT_BLOCKED
    assert "(--)|" in blocked_tty.stdout
    assert "\\(\u2022\u2022)/" not in blocked_tty.stdout

    # --no-mascot hides mascot even in interactive TTY
    no_mascot_res = RUNNER.invoke(
        app,
        ["check", str(bad_before), str(bad_after), "--no-mascot"],
        env={"FORCE_COLOR": "1"},
    )
    assert no_mascot_res.exit_code == EXIT_BLOCKED
    assert "(--)|" not in no_mascot_res.stdout
    assert "(\u2022\u2022)" not in no_mascot_res.stdout
    assert "(oo)" not in no_mascot_res.stdout

    # NO_MASCOT=1 env var hides mascot even in interactive TTY
    env_disabled = RUNNER.invoke(
        app,
        ["check", str(clean_before), str(clean_after)],
        env={"FORCE_COLOR": "1", "NO_MASCOT": "1"},
    )
    assert env_disabled.exit_code == EXIT_CLEAN
    assert "\\(\u2022\u2022)/" not in env_disabled.stdout
    assert "\\(oo)/" not in env_disabled.stdout

    # Non-TTY pipe suppresses mascot automatically
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    piped = RUNNER.invoke(app, ["check", str(bad_before), str(bad_after)])
    assert piped.exit_code == EXIT_BLOCKED
    assert "(--)|" not in piped.stdout
    assert "(\u2022\u2022)" not in piped.stdout


def test_mascot_never_leaks_into_json_output() -> None:
    bad_before = FIXTURES_DIR / "python_sabotaged_before.py"
    bad_after = FIXTURES_DIR / "python_sabotaged_after.py"
    clean_before = FIXTURES_DIR / "python_clean_before.py"
    clean_after = FIXTURES_DIR / "python_clean_after.py"

    for before, after, expected_code, expected_status in (
        (bad_before, bad_after, EXIT_BLOCKED, "BLOCKED"),
        (clean_before, clean_after, EXIT_CLEAN, "CLEAN"),
    ):
        res = RUNNER.invoke(
            app,
            ["check", str(before), str(after), "--json"],
            env={"FORCE_COLOR": "1"},
        )
        assert res.exit_code == expected_code
        parsed = json.loads(res.stdout)
        assert parsed["status"] == expected_status
        for glyph in ("(\u2022\u2022)", "(oo)", "(--)|", "(--)/", "\\(\u2022\u2022)/", "\\(oo)/"):
            assert glyph not in res.stdout


def test_mascot_ascii_fallback_and_animation_frames(tmp_path: Path) -> None:
    from rich.console import Console

    from zerolemma.engine import check_files
    from zerolemma.reporter import (
        MASCOT_IDLE_ASCII,
        MASCOT_IDLE_UNICODE,
        MASCOT_SCAN_ASCII,
        MASCOT_SCAN_UNICODE,
        QUIRKY_SKIT_NAMES,
        WORKING_DOT_FRAMES,
        WatchMascotLive,
        format_working_glow,
        get_mascot_glyph,
        render_check_results,
        supports_unicode_mascot,
    )

    # Verify 15s idle cadence (wide 4-col eye travel, rare left/right glance, blinks, no spinning arm)
    assert len(MASCOT_IDLE_UNICODE) == 150
    assert "(  \u2022\u2022  )/" in MASCOT_IDLE_UNICODE
    assert "(\u2022\u2022    )/" in MASCOT_IDLE_UNICODE
    assert "(    \u2022\u2022)/" in MASCOT_IDLE_UNICODE
    assert "(  --  )/" in MASCOT_IDLE_UNICODE
    assert "(  \u2022\u2022  )-" in MASCOT_IDLE_UNICODE
    assert MASCOT_IDLE_UNICODE.count("(\u2022\u2022    )/") <= 10
    assert MASCOT_IDLE_UNICODE.count("(    \u2022\u2022)/") <= 10
    assert "(\u2022\u2022)|" not in MASCOT_SCAN_UNICODE and "(\u2022\u2022)\\" not in MASCOT_SCAN_UNICODE

    assert "(  oo  )/" in MASCOT_IDLE_ASCII
    assert "(oo    )/" in MASCOT_IDLE_ASCII
    assert "(    oo)/" in MASCOT_IDLE_ASCII
    assert "(  --  )/" in MASCOT_IDLE_ASCII
    assert "(  oo  )-" in MASCOT_IDLE_ASCII
    assert "(  oo  )/" in MASCOT_SCAN_ASCII
    assert get_mascot_glyph("clean", unicode_ok=False) == "\\(oo)/"
    assert get_mascot_glyph("blocked", unicode_ok=False) == "(--)|"

    # Verify only the 2 special quirky skits exist (coffee_pop and typing)
    assert QUIRKY_SKIT_NAMES == ("coffee_pop", "typing")

    # Smooth monochrome grey working... / .. / . shimmer (no cyan or bright colors)
    assert "..." in WORKING_DOT_FRAMES and ".. " in WORKING_DOT_FRAMES and ".  " in WORKING_DOT_FRAMES
    glow_texts = [format_working_glow(i) for i in range(32)]
    glow_samples = [t.plain for t in glow_texts]
    assert any(s == "working..." for s in glow_samples)
    assert any(s == "working.. " for s in glow_samples)
    assert any(s == "working.  " for s in glow_samples)
    for t in glow_texts:
        for span in t.spans:
            assert "cyan" not in str(span.style)
            assert str(span.style).startswith("rgb(")

    # Non-UTF8 streams (ascii / cp437) must fall back to ASCII without UnicodeEncodeError
    for enc in ("ascii", "cp437", "cp1252"):
        raw_buf = io.BytesIO()
        stream = io.TextIOWrapper(raw_buf, encoding=enc, errors="strict")
        console = Console(file=stream, force_terminal=True, no_color=True, highlight=False, width=100)
        assert not supports_unicode_mascot(console)

        clean_result = check_files(
            FIXTURES_DIR / "python_clean_before.py",
            FIXTURES_DIR / "python_clean_after.py",
        )
        render_check_results([clean_result], console=console, show_mascot=True)
        stream.flush()
        text = raw_buf.getvalue().decode(enc)
        assert "\\(oo)/" in text
        assert "\u2022" not in text

    # Verify WatchMascotLive state transitions + quirky skit playback + SabotageWatcher on_scan_start hook
    watch_buf = io.StringIO()
    watch_console = Console(file=watch_buf, force_terminal=True, no_color=True, highlight=False, width=100)
    live = WatchMascotLive(console=watch_console, enabled=True)
    idle_text = live.render_status_line().plain
    assert "WATCHING" in idle_text
    assert "." in idle_text
    assert "working" not in idle_text
    # Fixed 3-row stage guarantees ZERO vertical jump when coffee_pop or typing slides in
    assert len(live.render_live_view().renderables) == 3
    live.trigger_random_skit("coffee_pop")
    live._frame += 6
    assert "c[_]" in live.render_status_line().plain
    assert len(live.render_live_view().renderables) == 3
    live.trigger_random_skit("typing")
    live._frame += 4
    assert "[:" in live.render_status_line().plain
    assert len(live.render_live_view().renderables) == 3
    live.set_state("scanning", "app.py")
    assert "working" in live.render_status_line().plain
    live.set_state("blocked", "app.py")
    assert "(--)|" in live.render_status_line().plain
    live.set_state("clean", "app.py")
    assert "[CLEAN]" in live.render_status_line().plain

    scanned: list[Path] = []
    target = tmp_path / "demo.py"
    target.write_text("def a():\n    return 1\n", encoding="utf-8", newline="\n")
    watcher = SabotageWatcher(
        tmp_path,
        Config(root=tmp_path),
        on_scan_start=lambda rel: scanned.append(rel),
    )
    watcher.snapshots.snapshot_workspace()
    target.write_text("def a():\n    return 2\n", encoding="utf-8", newline="\n")
    watcher.process_file_change(target)
    assert scanned == [Path("demo.py")]

