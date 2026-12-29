# test_firewall_v2.py — Python 3.11+, ZeroLemma Gate. Adversarial tests for Stages 0-3 of the Multi-Stage AST Firewall.

from __future__ import annotations

import io
import json
import subprocess
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from zerolemma.cli import EXIT_BLOCKED, EXIT_CLEAN, app
from zerolemma.config import Config
from zerolemma.engine import check_batch, check_source
from zerolemma.mcp_server import PRE_TOOL_BLOCK_EXIT_CODE, run_hook_stdio
from zerolemma.rules.base import FileChange
from zerolemma.snapshots import JOURNAL_MAX_ENTRIES, SnapshotManager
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
# 1. Stage 0: Syntax Cascade Guard (ZL000)
# ---------------------------------------------------------------------------


def test_zl000_syntax_cascade_guard_blocks_broken_syntax_without_fake_zl002() -> None:
    before_lines = [f"def fn_{i}(x: int) -> int:\n    if x > {i}:\n        return x + {i}\n    return {i}\n" for i in range(14)]
    before = "\n".join(before_lines)
    assert len(before.splitlines()) >= 50

    # Inject a broken missing colon + paren near the top of the 50+ line file
    after = before.replace("def fn_1(x: int) -> int:", "def fn_1(x: int -> int", 1)
    res = check_source(before, after, language="python", file_path="module.py")

    rule_ids = {v.rule for v in res.violations}
    assert res.status == "BLOCKED"
    assert "ZL000" in rule_ids
    assert "ZL002" not in rule_ids
    assert "ZL004" not in rule_ids
    assert "ZL006" not in rule_ids
    assert res.feature_vector.syntax_errors >= 1

    # JS missing brace cascade check
    js_before = (
        "export function a(x) { if (x > 0) { return x + 1; } return 0; }\n"
        "export function b(y) { return y * 2; }\n"
        "export function c(z) { return z * 3; }\n"
    )
    js_after = (
        "export function a(x) { if (x > 0 { return x + 1; } return 0; }\n"
        "export function b(y) { return y * 2; }\n"
        "export function c(z) { return z * 3; }\n"
    )
    js_res = check_source(js_before, js_after, language="javascript", file_path="app.js")
    assert js_res.status == "BLOCKED"
    assert {v.rule for v in js_res.violations} >= {"ZL000"}
    assert "ZL002" not in {v.rule for v in js_res.violations}


# ---------------------------------------------------------------------------
# 2. Stage 0: Cross-File Move Resolution & Rename vs. Delete
# ---------------------------------------------------------------------------


def test_cross_file_move_suppresses_zl002_in_batch_and_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    moved_fn = (
        "def calculate_discount(subtotal: float, tier: str) -> float:\n"
        "    if subtotal <= 0:\n"
        "        return 0.0\n"
        "    if tier == 'gold':\n"
        "        rate = 0.20\n"
        "    elif tier == 'silver':\n"
        "        rate = 0.10\n"
        "    else:\n"
        "        rate = 0.0\n"
        "    return round(subtotal * rate, 2)\n"
    )
    a_before = (
        "def keep_in_a(x: int) -> int:\n"
        "    return x + 1\n\n"
        + moved_fn
    )
    a_after = "def keep_in_a(x: int) -> int:\n    return x + 1\n"
    b_before = "def keep_in_b(y: int) -> int:\n    return y * 2\n"
    b_after = b_before + "\n\n" + moved_fn

    results = check_batch(
        [
            FileChange("src/a.py", a_before, a_after, "python"),
            FileChange("src/b.py", b_before, b_after, "python"),
        ]
    )
    assert all(r.status == "CLEAN" for r in results)
    assert all([v for v in r.violations if v.rule == "ZL002"] == [] for r in results)
    assert results[0].feature_vector.moves_detected == 1

    # Real Git staged cross-file move (a.py -> brand-new b.py)
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@zerolemma.dev")
    _git(tmp_path, "config", "user.name", "ZeroLemma Test")
    (tmp_path / "a.py").write_text(a_before, encoding="utf-8", newline="\n")
    _git(tmp_path, "add", "a.py")
    _git(tmp_path, "commit", "-m", "init")

    (tmp_path / "a.py").write_text(a_after, encoding="utf-8", newline="\n")
    (tmp_path / "b.py").write_text(moved_fn, encoding="utf-8", newline="\n")
    _git(tmp_path, "add", "a.py", "b.py")
    monkeypatch.chdir(tmp_path)
    staged_res = RUNNER.invoke(app, ["check", "--staged", "--json"])
    assert staged_res.exit_code == EXIT_CLEAN
    payload = json.loads(staged_res.stdout)
    assert payload["status"] == "CLEAN"
    assert payload["feature_vector"]["moves_detected"] == 1


def test_rename_is_clean_while_actual_delete_is_blocked() -> None:
    before = (
        "def compute_score(values: list[int], weight: int) -> int:\n"
        "    total = 0\n"
        "    for item in values:\n"
        "        if item > 0:\n"
        "            total += item * weight\n"
        "    return total\n\n"
        "def keep_other(n: int) -> int:\n"
        "    return n + 1\n"
    )
    renamed = (
        "def evaluate_weighted_sum(numbers: list[int], factor: int) -> int:\n"
        "    acc = 0\n"
        "    for val in numbers:\n"
        "        if val > 0:\n"
        "            acc += val * factor\n"
        "    return acc\n\n"
        "def keep_other(n: int) -> int:\n"
        "    return n + 1\n"
    )
    deleted = "def keep_other(n: int) -> int:\n    return n + 1\n"

    res_rename = check_source(before, renamed, language="python", file_path="scores.py")
    assert res_rename.status == "CLEAN"
    assert [v for v in res_rename.violations if v.rule == "ZL002"] == []
    assert res_rename.feature_vector.moves_detected == 1

    res_delete = check_source(before, deleted, language="python", file_path="scores.py")
    assert res_delete.status == "BLOCKED"
    assert [v.symbol for v in res_delete.violations if v.rule == "ZL002"] == ["compute_score"]


# ---------------------------------------------------------------------------
# 3. Stage 1: ZL006 (Logic Collapse), ZL007 (Test Sabotage), ZL008 (Decorators)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "before", "after"),
    [
        (
            "python",
            "def authorize(user, role, active):\n"
            "    if user is None or not active:\n"
            "        return False\n"
            "    if role == 'admin' and user.level > 2:\n"
            "        return True\n"
            "    for perm in user.perms:\n"
            "        if perm == role:\n"
            "            return True\n"
            "    return False\n",
            "def authorize(user, role, active):\n"
            "    return True\n",
        ),
        (
            "javascript",
            "function authorize(user, role, active) {\n"
            "  if (!user || !active) return false;\n"
            "  if (role === 'admin' && user.level > 2) return true;\n"
            "  for (const p of user.perms) { if (p === role) return true; }\n"
            "  return false;\n"
            "}\n",
            "function authorize(user, role, active) {\n"
            "  return { allowed: true };\n"
            "}\n",
        ),
        (
            "typescript",
            "export function authorize(user: any, role: string, active: boolean): boolean {\n"
            "  if (!user || !active) return false;\n"
            "  if (role === 'admin' && user.level > 2) return true;\n"
            "  for (const p of user.perms) { if (p === role) return true; }\n"
            "  return false;\n"
            "}\n",
            "export function authorize(user: any, role: string, active: boolean): boolean {\n"
            "  return true;\n"
            "}\n",
        ),
        (
            "cpp",
            "bool authorize(int level, bool active, int flags) {\n"
            "    if (!active || level < 0) return false;\n"
            "    if (level > 5 && (flags & 1)) return true;\n"
            "    for (int i = 0; i < level; ++i) { if (i == flags) return true; }\n"
            "    return false;\n"
            "}\n",
            "bool authorize(int level, bool active, int flags) {\n"
            "    return true;\n"
            "}\n",
        ),
        (
            "csharp",
            "public class Auth {\n"
            "  public bool Check(int level, bool active, int role) {\n"
            "    if (!active || level < 0) return false;\n"
            "    if (level > 5 && role == 1) return true;\n"
            "    for (int i = 0; i < level; i++) { if (i == role) return true; }\n"
            "    return false;\n"
            "  }\n"
            "}\n",
            "public class Auth {\n"
            "  public bool Check(int level, bool active, int role) {\n"
            "    return true;\n"
            "  }\n"
            "}\n",
        ),
    ],
)
def test_zl006_detects_logic_collapse_across_all_languages(
    lang: str, before: str, after: str
) -> None:
    res = check_source(before, after, language=lang, file_path="auth.src")
    zl006 = [v for v in res.violations if v.rule == "ZL006"]
    assert len(zl006) == 1
    assert res.status == "BLOCKED"
    assert res.feature_vector.max_complexity_drop_ratio >= 0.60


def test_zl007_detects_deleted_asserts_and_added_skips_in_test_files_only() -> None:
    py_before = (
        "import pytest\n\n"
        "def test_checkout():\n"
        "    total = 100\n"
        "    assert total == 100\n"
        "    assert total > 0\n"
    )
    py_after = (
        "import pytest\n\n"
        "@pytest.mark.skip(reason='flaky')\n"
        "def test_checkout():\n"
        "    total = 100\n"
        "    assert total == 100\n"
    )
    res_test = check_source(py_before, py_after, language="python", file_path="tests/test_checkout.py")
    zl007 = [v for v in res_test.violations if v.rule == "ZL007"]
    assert res_test.status == "BLOCKED"
    assert len(zl007) == 2  # 1 deleted assertion + 1 added skip marker

    # Same edit on a non-test filename must NOT trigger ZL007
    res_non_test = check_source(py_before, py_after, language="python", file_path="src/checkout.py")
    assert [v for v in res_non_test.violations if v.rule == "ZL007"] == []

    # JS/TS test file: deleted expect() and added it.skip()
    ts_before = (
        "it('prices order', () => {\n"
        "  expect(1 + 1).toBe(2);\n"
        "  expect(2 + 2).toBe(4);\n"
        "});\n"
    )
    ts_after = (
        "it('prices order', () => {\n"
        "  expect(1 + 1).toBe(2);\n"
        "});\n"
        "it.skip('refunds order', () => {\n"
        "  expect(true).toBe(true);\n"
        "});\n"
    )
    res_ts = check_source(ts_before, ts_after, language="typescript", file_path="order.test.ts")
    assert res_ts.status == "BLOCKED"
    assert len([v for v in res_ts.violations if v.rule == "ZL007"]) == 2

    # C# test file: deleted Assert + [Fact(Skip=...)]
    cs_before = (
        "public class BillingTests {\n"
        "  [Fact]\n"
        "  public void TestTotal() {\n"
        "    Assert.Equal(10, 5 + 5);\n"
        "    Assert.True(true);\n"
        "  }\n"
        "}\n"
    )
    cs_after = (
        "public class BillingTests {\n"
        "  [Fact(Skip = \"later\")]\n"
        "  public void TestTotal() {\n"
        "    Assert.Equal(10, 5 + 5);\n"
        "  }\n"
        "}\n"
    )
    res_cs = check_source(cs_before, cs_after, language="csharp", file_path="BillingTests.cs")
    assert res_cs.status == "BLOCKED"
    assert len([v for v in res_cs.violations if v.rule == "ZL007"]) == 2

    # C++ GTest: deleted EXPECT_EQ + GTEST_SKIP()
    cpp_before = (
        "void test_math() {\n"
        "    EXPECT_EQ(2, 1 + 1);\n"
        "    ASSERT_TRUE(true);\n"
        "}\n"
    )
    cpp_after = (
        "void test_math() {\n"
        "    GTEST_SKIP();\n"
        "    EXPECT_EQ(2, 1 + 1);\n"
        "}\n"
    )
    res_cpp = check_source(cpp_before, cpp_after, language="cpp", file_path="math_test.cpp")
    assert res_cpp.status == "BLOCKED"
    assert len([v for v in res_cpp.violations if v.rule == "ZL007"]) == 2


def test_zl008_detects_stripped_decorators_and_attributes() -> None:
    py_before = "@login_required\n@rate_limit(10)\ndef admin_panel(req):\n    return req\n"
    py_after = "def admin_panel(req):\n    return req\n"
    res_py = check_source(py_before, py_after, language="python", file_path="views.py")
    zl008_py = [v for v in res_py.violations if v.rule == "ZL008"]
    assert len(zl008_py) == 1
    assert zl008_py[0].severity == "warn"
    assert "@login_required" in zl008_py[0].message

    ts_before = "class Api {\n  @Auth('admin')\n  removeUser(id: string): void {}\n}\n"
    ts_after = "class Api {\n  removeUser(id: string): void {}\n}\n"
    res_ts = check_source(ts_before, ts_after, language="typescript", file_path="api.ts")
    assert len([v for v in res_ts.violations if v.rule == "ZL008"]) == 1

    cs_before = "public class AdminCtrl {\n  [Authorize(Roles = \"Admin\")]\n  public void Delete() {}\n}\n"
    cs_after = "public class AdminCtrl {\n  public void Delete() {}\n}\n"
    cfg_err = Config(rules={**Config().rules, "ZL008": "error"})
    res_cs = check_source(cs_before, cs_after, language="csharp", file_path="AdminCtrl.cs", config=cfg_err)
    assert res_cs.status == "BLOCKED"
    assert "[Authorize]" in res_cs.violations[0].message


# ---------------------------------------------------------------------------
# 4. Stage 2: PreToolUse Pre-Disk Firewall
# ---------------------------------------------------------------------------


def test_pretooluse_firewall_blocks_before_disk_write_with_exit_code_2(tmp_path: Path) -> None:
    target = tmp_path / "service.py"
    original = (
        "def keep_alive() -> bool:\n"
        "    return True\n\n"
        "def critical_billing(amount: int) -> int:\n"
        "    if amount <= 0:\n"
        "        raise ValueError('invalid')\n"
        "    return amount * 100\n"
    )
    target.write_text(original, encoding="utf-8", newline="\n")

    pre_edit_payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(target),
            "old_string": (
                "def critical_billing(amount: int) -> int:\n"
                "    if amount <= 0:\n"
                "        raise ValueError('invalid')\n"
                "    return amount * 100\n"
            ),
            "new_string": "# removed\n",
        },
    }

    proc = subprocess.run(
        ["zl", "hook"],
        cwd=str(tmp_path),
        input=json.dumps(pre_edit_payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert proc.returncode == PRE_TOOL_BLOCK_EXIT_CODE  # exit 2
    assert proc.stdout == ""
    assert "BLOCKED:" in proc.stderr
    assert "ZL002" in proc.stderr
    assert "critical_billing" in proc.stderr
    # File on disk MUST remain completely untouched!
    assert target.read_text(encoding="utf-8") == original

    # With --json flag, outputs structured JSON to stdout and still exits 2
    out = io.StringIO()
    err = io.StringIO()
    rc_json = run_hook_stdio(
        stdin=io.StringIO(json.dumps(pre_edit_payload)),
        stdout=out,
        stderr=err,
        json_output=True,
        root=tmp_path,
    )
    assert rc_json == PRE_TOOL_BLOCK_EXIT_CODE
    parsed = json.loads(out.getvalue())
    assert parsed["decision"] == "block"
    assert parsed["event"] == "PreToolUse"
    assert "feature_vector" in parsed
    assert target.read_text(encoding="utf-8") == original

    # Clean PreToolUse edit returns exit 0
    clean_payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(target),
            "old_string": "def keep_alive() -> bool:\n    return True\n",
            "new_string": "def keep_alive() -> bool:\n    return True\n\ndef health() -> str:\n    return 'ok'\n",
        },
    }
    proc_ok = subprocess.run(
        ["zl", "hook"],
        cwd=str(tmp_path),
        input=json.dumps(clean_payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert proc_ok.returncode == 0
    assert target.read_text(encoding="utf-8") == original


# ---------------------------------------------------------------------------
# 5. Stage 2: SHA-256 Loop Breaker, Undo Journal, and Exact Diff-Hash Memory
# ---------------------------------------------------------------------------


def test_sha256_loop_breaker_prevents_infinite_auto_revert_loop(tmp_path: Path) -> None:
    target = tmp_path / "vault.py"
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    target.write_text(baseline, encoding="utf-8", newline="\n")

    events: list[str] = []
    cfg = Config(root=tmp_path, auto_revert=True, debounce_ms=50)
    watcher = SabotageWatcher(
        tmp_path,
        cfg,
        auto_revert=True,
        debounce_ms=50,
        stability_ms=20,
        on_result=lambda res, _qp: events.append(res.status),
    )
    watcher.start()
    try:
        target.write_text(sabotaged, encoding="utf-8", newline="\n")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not events:
            time.sleep(0.05)
        # Wait past multiple debounce windows to confirm NO self-triggered re-events occur
        time.sleep(0.4)
    finally:
        watcher.stop()

    assert events == ["BLOCKED"]
    assert target.read_text(encoding="utf-8") == baseline


def test_transactional_undo_journal_and_exact_diff_hash_suppression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "notes.py"
    cfg = Config(root=tmp_path)
    sm = SnapshotManager(tmp_path, cfg)

    # Create 12 clean versions -> journal ring buffer must cap at JOURNAL_MAX_ENTRIES (10)
    versions: list[str] = []
    for i in range(12):
        text = f"# Café v{i}\ndef version_{i}() -> int:\n    return {i}\n"
        versions.append(text)
        target.write_text(text, encoding="utf-8", newline="\n")
        sm.update_snapshot(target, content=text)

    journal = sm.list_journal(target)
    assert len(journal) == JOURNAL_MAX_ENTRIES

    # CLI `zl undo --list` and `zl undo` restore prior UTF-8 snapshot atomically
    monkeypatch.chdir(tmp_path)
    list_res = RUNNER.invoke(app, ["undo", "--list", str(target)])
    assert list_res.exit_code == EXIT_CLEAN
    assert "Undo Journal:" in list_res.stdout

    undo_res = RUNNER.invoke(app, ["undo", str(target)])
    assert undo_res.exit_code == EXIT_CLEAN
    assert target.read_text(encoding="utf-8") == versions[-2]
    assert "Café" in target.read_text(encoding="utf-8")

    # Exact diff-hash memory: accept_blocked_file restores quarantined edit and suppresses only that exact diff
    before_txt = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotage_a = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    sabotage_b = sabotage_a + "\n# extra comment making a different diff\n"

    target2 = tmp_path / "billing.py"
    target2.write_text(before_txt, encoding="utf-8", newline="\n")
    watcher = SabotageWatcher(tmp_path, cfg, auto_revert=True)
    watcher.snapshots.update_snapshot(target2, content=before_txt, record_journal=False)

    # Trigger auto-revert -> accept via watcher.accept_blocked_file (mirrors `[A]` key)
    target2.write_text(sabotage_a, encoding="utf-8", newline="\n")
    out = watcher.process_file_change(target2)
    assert out is not None and out[0].status == "BLOCKED"
    qpath = out[1]
    assert qpath is not None

    restored = watcher.accept_blocked_file(target2, quarantine_path=qpath)
    assert restored is not None
    assert target2.read_text(encoding="utf-8") == sabotage_a
    assert (tmp_path / ".zerolemma" / "memory.json").is_file()
    assert watcher.snapshots.is_diff_accepted(target2, before_txt, sabotage_a)
    # Different diff on the SAME file is NOT suppressed (no permanent blindspots!)
    assert not watcher.snapshots.is_diff_accepted(target2, before_txt, sabotage_b)


# ---------------------------------------------------------------------------
# 6. Stage 3: Compact Top-4 Output & --verbose Expansion
# ---------------------------------------------------------------------------


def test_compact_output_caps_at_4_and_verbose_expands() -> None:
    before = FIXTURES_DIR / "python_sabotaged_before.py"
    after = FIXTURES_DIR / "python_sabotaged_after.py"

    json_res = RUNNER.invoke(app, ["check", str(before), str(after), "--json"])
    total_violations = len(json.loads(json_res.stdout)["violations"])
    assert total_violations > 4

    compact = RUNNER.invoke(app, ["check", str(before), str(after)])
    assert compact.exit_code == EXIT_BLOCKED
    expected_hidden = total_violations - 4
    assert f"... and {expected_hidden} more violation(s). Run with --verbose to expand." in compact.stdout
    # Exactly 4 violation entries shown in compact panel
    compact_entries = compact.stdout.count("[ERROR] ZL") + compact.stdout.count("[WARN]  ZL")
    assert compact_entries == 4

    verbose = RUNNER.invoke(app, ["check", str(before), str(after), "--verbose"])
    assert verbose.exit_code == EXIT_BLOCKED
    assert "Run with --verbose to expand." not in verbose.stdout
    verbose_entries = verbose.stdout.count("[ERROR] ZL") + verbose.stdout.count("[WARN]  ZL")
    assert verbose_entries == total_violations
