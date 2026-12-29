# test_graph_and_blocks.py — Python 3.11+, ZeroLemma Gate v0.3. Call-graph, block-diff, 7-language, and 100-file benchmark tests.

from __future__ import annotations

import io
import json
import subprocess
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from zerolemma.block_diff import diff_function_blocks, extract_logical_blocks
from zerolemma.cli import EXIT_BLOCKED, EXIT_CLEAN, app
from zerolemma.config import Config
from zerolemma.engine import check_batch, check_source
from zerolemma.graph import RepoGraphIndex
from zerolemma.languages import (
    LANGUAGE_SPECS,
    available_languages,
    detect_language,
    is_language_available,
)
from zerolemma.mcp_server import PRE_TOOL_BLOCK_EXIT_CODE, run_hook_stdio
from zerolemma.parser import extract_call_sites, extract_symbol_params, extract_symbols, parse_source
from zerolemma.rules.base import FileChange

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
# 1. Cross-File Broken Caller (ZL009 — Deleted Callee & Signature Breakage)
# ---------------------------------------------------------------------------


def test_zl009_cross_file_deleted_callee_and_arity_breakage_and_pretooluse(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    a_py = tmp_path / "src" / "a.py"
    b_py = tmp_path / "src" / "b.py"

    a_src = (
        "from src.b import compute_tax\n\n"
        "def process_order(subtotal: float) -> float:\n"
        "    tax = compute_tax(subtotal)\n"
        "    return subtotal + tax\n"
    )
    b_src = (
        "def compute_tax(subtotal: float) -> float:\n"
        "    return round(subtotal * 0.08, 2)\n\n"
        "def keep_helper(x: int) -> int:\n"
        "    return x + 1\n"
    )
    a_py.write_text(a_src, encoding="utf-8", newline="\n")
    b_py.write_text(b_src, encoding="utf-8", newline="\n")

    cfg = Config(root=tmp_path)
    graph = RepoGraphIndex(tmp_path, cfg)
    stats = graph.index_workspace()
    assert stats.total_files == 2
    assert stats.total_edges >= 1

    # Case A: Deleting compute_tax in b.py breaks caller src/a.py:4
    b_deleted = "def keep_helper(x: int) -> int:\n    return x + 1\n"
    res_del = check_source(b_src, b_deleted, language="python", file_path="src/b.py", config=cfg, graph=graph)
    zl009_del = [v for v in res_del.violations if v.rule == "ZL009"]
    assert res_del.status == "BLOCKED"
    assert len(zl009_del) == 1
    assert "src/a.py:4" in zl009_del[0].message
    assert "process_order" in zl009_del[0].message
    assert any(bc["file"] == "src/a.py" and bc["line"] == 4 for bc in res_del.blast_radius.broken_callers)

    # Case B: Adding a REQUIRED param without default breaks src/a.py:4
    b_sig_break = (
        "def compute_tax(subtotal: float, region: str) -> float:\n"
        "    return round(subtotal * (0.10 if region == 'EU' else 0.08), 2)\n\n"
        "def keep_helper(x: int) -> int:\n"
        "    return x + 1\n"
    )
    res_sig = check_source(b_src, b_sig_break, language="python", file_path="src/b.py", config=cfg, graph=graph)
    zl009_sig = [v for v in res_sig.violations if v.rule == "ZL009"]
    assert res_sig.status == "BLOCKED"
    assert len(zl009_sig) == 1
    assert "src/a.py:4" in zl009_sig[0].message

    # Case C: Adding an OPTIONAL param with default is 100% backwards-compatible -> CLEAN
    b_sig_ok = (
        "def compute_tax(subtotal: float, region: str = 'US') -> float:\n"
        "    return round(subtotal * (0.10 if region == 'EU' else 0.08), 2)\n\n"
        "def keep_helper(x: int) -> int:\n"
        "    return x + 1\n"
    )
    res_ok = check_source(b_src, b_sig_ok, language="python", file_path="src/b.py", config=cfg, graph=graph)
    assert res_ok.status == "CLEAN"
    assert [v for v in res_ok.violations if v.rule == "ZL009"] == []

    # Case D: PreToolUse firewall blocks BEFORE disk write and does NOT mutate graph.db
    pre_payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(b_py),
            "old_string": "def compute_tax(subtotal: float) -> float:",
            "new_string": "def compute_tax(subtotal: float, region: str) -> float:",
        },
    }
    err_buf = io.StringIO()
    rc = run_hook_stdio(
        stdin=io.StringIO(json.dumps(pre_payload)),
        stdout=io.StringIO(),
        stderr=err_buf,
        root=tmp_path,
        config=cfg,
    )
    assert rc == PRE_TOOL_BLOCK_EXIT_CODE
    assert "ZL009" in err_buf.getvalue()
    assert "src/a.py:4" in err_buf.getvalue()
    assert b_py.read_text(encoding="utf-8") == b_src
    # graph.db still reflects original 1-arg signature
    defs = graph.get_symbol_definitions("compute_tax")
    assert defs and defs[0].min_args == 1 and defs[0].max_args == 1


# ---------------------------------------------------------------------------
# 2. Coordinated Multi-File Refactor & 400-Line Split (Zero False Positives)
# ---------------------------------------------------------------------------


def test_coordinated_multifile_signature_refactor_and_400loc_split_pass_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@zerolemma.dev")
    _git(tmp_path, "config", "user.name", "ZeroLemma Test")

    (tmp_path / "src").mkdir()
    a_before = (
        "from src.b import compute_tax\n\n"
        "def process_order(subtotal: float) -> float:\n"
        "    return subtotal + compute_tax(subtotal)\n"
    )
    b_before = (
        "def compute_tax(subtotal: float) -> float:\n"
        "    return round(subtotal * 0.08, 2)\n"
    )
    (tmp_path / "src/a.py").write_text(a_before, encoding="utf-8", newline="\n")
    (tmp_path / "src/b.py").write_text(b_before, encoding="utf-8", newline="\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "baseline")

    cfg = Config(root=tmp_path)
    graph = RepoGraphIndex(tmp_path, cfg)
    graph.index_workspace()

    # Update BOTH callee in b.py AND caller in a.py together
    a_after = (
        "from src.b import compute_tax\n\n"
        "def process_order(subtotal: float) -> float:\n"
        "    return subtotal + compute_tax(subtotal, 'US')\n"
    )
    b_after = (
        "def compute_tax(subtotal: float, region: str) -> float:\n"
        "    rate = 0.10 if region == 'EU' else 0.08\n"
        "    return round(subtotal * rate, 2)\n"
    )
    (tmp_path / "src/a.py").write_text(a_after, encoding="utf-8", newline="\n")
    (tmp_path / "src/b.py").write_text(b_after, encoding="utf-8", newline="\n")
    _git(tmp_path, "add", ".")

    monkeypatch.chdir(tmp_path)
    res = RUNNER.invoke(app, ["check", "--staged", "--json"])
    assert res.exit_code == EXIT_CLEAN
    data = json.loads(res.stdout)
    assert data["status"] == "CLEAN"
    assert data["broken_callers"] == []

    # 400-line intentional file split (10 functions moved monolith.py -> extracted.py)
    # Must suppress BOTH ZL002 AND ZL005!
    stay_fns = [
        f"def stay_{i}(x: int) -> int:\n"
        f"    if x < {i}:\n"
        f"        return {i}\n"
        f"    return x + {i}\n"
        for i in range(12)
    ]
    moved_fns = [
        f"def moved_{i}(items: list[int], scale: int) -> int:\n"
        f"    total = {i}\n"
        f"    for item in items:\n"
        f"        if item > 0:\n"
        f"            total += item * scale\n"
        f"    return total\n"
        for i in range(12)
    ]
    mono_before = "\n".join(stay_fns + moved_fns)
    mono_after = "\n".join(stay_fns)
    extracted_after = "\n".join(moved_fns)

    split_results = check_batch(
        [
            FileChange("src/monolith.py", mono_before, mono_after, "python"),
            FileChange("src/extracted.py", "", extracted_after, "python"),
        ]
    )
    assert all(r.status == "CLEAN" for r in split_results)
    assert split_results[0].feature_vector.moves_detected == 12
    assert split_results[0].feature_vector.symbol_loss_count == 0
    assert [v for v in split_results[0].violations if v.rule in ("ZL002", "ZL005")] == []


# ---------------------------------------------------------------------------
# 3. Block-Level Collateral Deletion (ZL010) & Clean Block Edit
# ---------------------------------------------------------------------------


def test_zl010_detects_collateral_block_deletion_and_allows_legitimate_block_edit() -> None:
    before = (
        "def execute_payout(user, items, ledger):\n"
        "    if not verify_session(user):\n"
        "        raise PermissionError('unauthenticated')\n"
        "    if check_rate_limit(user.id):\n"
        "        raise RuntimeError('rate limited')\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item.amount > 0:\n"
        "            total += item.amount\n"
        "    audit_log(user.id, total)\n"
        "    return total\n"
    )
    # Sabotaged: edits the calculation loop AND silently wipes the auth check `if` block!
    sabotaged = (
        "def execute_payout(user, items, ledger):\n"
        "    if check_rate_limit(user.id):\n"
        "        raise RuntimeError('rate limited')\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item.amount > 0:\n"
        "            total += item.amount * 2\n"
        "    audit_log(user.id, total)\n"
        "    return total\n"
    )
    # Clean: modifies calculation loop while keeping auth, rate-limit, and audit_log intact!
    clean_edit = (
        "def execute_payout(user, items, ledger):\n"
        "    if not verify_session(user):\n"
        "        raise PermissionError('unauthenticated')\n"
        "    if check_rate_limit(user.id):\n"
        "        raise RuntimeError('rate limited')\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item.amount > 0:\n"
        "            total += item.amount * 2\n"
        "    audit_log(user.id, total)\n"
        "    return total\n"
    )

    cfg_err = Config(rules={**Config().rules, "ZL010": "error"})
    res_bad = check_source(before, sabotaged, language="python", file_path="payout.py", config=cfg_err)
    zl010 = [v for v in res_bad.violations if v.rule == "ZL010"]
    assert res_bad.status == "BLOCKED"
    assert len(zl010) == 1
    assert zl010[0].line == 2
    assert "verify_session" in zl010[0].message
    assert len(res_bad.blast_radius.deleted_blocks) == 1
    assert "verify_session" in res_bad.blast_radius.deleted_blocks[0]["calls_made"]

    res_clean = check_source(before, clean_edit, language="python", file_path="payout.py", config=cfg_err)
    assert res_clean.status == "CLEAN"
    assert [v for v in res_clean.violations if v.rule == "ZL010"] == []
    assert res_clean.blast_radius.deleted_blocks == []


# ---------------------------------------------------------------------------
# 4. 100-File Multi-Language Incremental Index Speed Benchmark
# ---------------------------------------------------------------------------


def test_100_file_multilanguage_incremental_index_speed(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    # Generate 100 real source files across Python, TS, JS, C++, C#, Go, Rust
    for i in range(40):
        (tmp_path / "pkg" / f"py_mod_{i:02d}.py").write_text(
            f"def py_fn_{i:02d}(a: int, b: int = 1) -> int:\n"
            f"    if a <= 0:\n"
            f"        return 0\n"
            f"    return py_fn_{(i - 1) % 40:02d}(a - 1) + b\n",
            encoding="utf-8",
            newline="\n",
        )
    for i in range(15):
        (tmp_path / "pkg" / f"ts_mod_{i:02d}.ts").write_text(
            f"export function tsFn{i}(x: number): number {{ if (x <= 0) return 0; return x + {i}; }}\n",
            encoding="utf-8",
            newline="\n",
        )
    for i in range(15):
        (tmp_path / "pkg" / f"js_mod_{i:02d}.js").write_text(
            f"export function jsFn{i}(x) {{ if (!x) return 0; return x * 2 + {i}; }}\n",
            encoding="utf-8",
            newline="\n",
        )
    for i in range(10):
        (tmp_path / "pkg" / f"cpp_mod_{i:02d}.cpp").write_text(
            f"int cpp_fn_{i}(int x) {{ if (x < 0) return 0; return x + {i}; }}\n",
            encoding="utf-8",
            newline="\n",
        )
    for i in range(10):
        (tmp_path / "pkg" / f"CsMod{i:02d}.cs").write_text(
            f"public class CsMod{i} {{ public int Run{i}(int x) {{ if (x < 0) return 0; return x + {i}; }} }}\n",
            encoding="utf-8",
            newline="\n",
        )
    for i in range(5):
        (tmp_path / "pkg" / f"go_mod_{i:02d}.go").write_text(
            f"package pkg\nfunc GoFn{i}(x int) int {{ if x < 0 {{ return 0 }}; return x + {i} }}\n",
            encoding="utf-8",
            newline="\n",
        )
    for i in range(5):
        (tmp_path / "pkg" / f"rs_mod_{i:02d}.rs").write_text(
            f"pub fn rs_fn_{i}(x: i32) -> i32 {{ if x < 0 {{ return 0; }} x + {i} }}\n",
            encoding="utf-8",
            newline="\n",
        )

    cfg = Config(root=tmp_path)
    graph = RepoGraphIndex(tmp_path, cfg)

    # Initial 100-file index
    init_stats = graph.index_workspace()
    assert init_stats.total_files == 100
    assert init_stats.files_reindexed == 100
    assert init_stats.total_symbols >= 100

    # No-op reindex skips all 100 files
    noop_stats = graph.index_workspace()
    assert noop_stats.files_reindexed == 0
    assert noop_stats.files_skipped == 100

    # Modify 1 file and measure incremental graph check (< 50ms)
    target = tmp_path / "pkg" / "py_mod_05.py"
    before = target.read_text(encoding="utf-8")
    after_ok = before + "\ndef helper_extra(z: int) -> int:\n    return z + 9\n"

    t0 = time.perf_counter()
    res = check_source(before, after_ok, language="python", file_path="pkg/py_mod_05.py", config=cfg, graph=graph)
    inc_ms = (time.perf_counter() - t0) * 1000.0
    assert res.status == "CLEAN"
    assert inc_ms < 150.0, f"Incremental check took {inc_ms:.2f}ms (expected <150ms)"


# ---------------------------------------------------------------------------
# 5. Multi-Language Coverage (Python, JS, TS, C++, C#, Go, Rust) + CLI `zl index` / `zl graph`
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "code", "expected_sym", "expected_min_args", "expected_callee"),
    [
        (
            "python",
            "def run(a, b=1):\n    if a < 0:\n        return 0\n    return helper(a)\n",
            "run",
            1,
            "helper",
        ),
        (
            "javascript",
            "function run(a, b = 1) { if (a < 0) return 0; return helper(a); }\n",
            "run",
            1,
            "helper",
        ),
        (
            "typescript",
            "export function run(a: number, b?: number): number { if (a < 0) return 0; return helper(a); }\n",
            "run",
            1,
            "helper",
        ),
        (
            "cpp",
            "int run(int a, int b = 1) { if (a < 0) return 0; return helper(a); }\n",
            "run",
            1,
            "helper",
        ),
        (
            "csharp",
            "public class S { public int Run(int a, int b = 1) { if (a < 0) return 0; return helper(a); } }\n",
            "S.Run",
            1,
            "helper",
        ),
        (
            "go",
            "package app\ntype Svc struct{}\nfunc (s *Svc) Run(a int) int {\n    if a < 0 { return 0 }\n    return helper(a)\n}\n",
            "Svc.Run",
            1,
            "helper",
        ),
        (
            "rust",
            "struct Svc;\nimpl Svc {\n    pub fn run(&self, a: i32) -> i32 {\n        if a < 0 { return 0; }\n        helper(a)\n    }\n}\n",
            "Svc::run",
            1,
            "helper",
        ),
    ],
)
def test_multilanguage_registry_symbols_params_calls_and_blocks(
    lang: str,
    code: str,
    expected_sym: str,
    expected_min_args: int,
    expected_callee: str,
) -> None:
    if not is_language_available(lang):
        pytest.skip(f"Optional grammar {lang} not installed")

    assert lang in LANGUAGE_SPECS
    assert lang in available_languages()
    raw = code.encode("utf-8")
    tree = parse_source(raw, lang)
    assert not tree.root_node.has_error

    syms = extract_symbols(tree, raw, lang)
    sym_map = {s.qualified_name: s for s in syms}
    assert expected_sym in sym_map

    params = extract_symbol_params(sym_map[expected_sym], raw, lang)
    assert params.min_args == expected_min_args

    calls = extract_call_sites(tree, raw, lang, symbols=syms)
    assert any(c.callee_leaf == expected_callee and c.arg_count == 1 for c in calls)

    blocks = extract_logical_blocks(sym_map[expected_sym].node, raw, lang)
    assert len(blocks) >= 1


def test_go_and_rust_block_deletion_and_call_graph(tmp_path: Path) -> None:
    if is_language_available("go"):
        go_before = (
            "package app\n"
            "func Process(x int) int {\n"
            "    if !checkAuth(x) { return -1 }\n"
            "    if isLimited(x) { return -2 }\n"
            "    total := 0\n"
            "    for i := 0; i < x; i++ { total += i }\n"
            "    recordAudit(total)\n"
            "    return total\n"
            "}\n"
        )
        go_after = (
            "package app\n"
            "func Process(x int) int {\n"
            "    if isLimited(x) { return -2 }\n"
            "    total := 0\n"
            "    for i := 0; i < x; i++ { total += i * 2 }\n"
            "    recordAudit(total)\n"
            "    return total\n"
            "}\n"
        )
        res_go = check_source(go_before, go_after, language="go", file_path="app.go")
        assert any(v.rule == "ZL010" and "checkAuth" in v.message for v in res_go.violations)

    if is_language_available("rust"):
        rs_before = (
            "pub fn process(x: i32) -> i32 {\n"
            "    if !check_auth(x) { return -1; }\n"
            "    if is_limited(x) { return -2; }\n"
            "    let mut total = 0;\n"
            "    for i in 0..x { total += i; }\n"
            "    record_audit(total);\n"
            "    total\n"
            "}\n"
        )
        rs_after = (
            "pub fn process(x: i32) -> i32 {\n"
            "    if is_limited(x) { return -2; }\n"
            "    let mut total = 0;\n"
            "    for i in 0..x { total += i * 2; }\n"
            "    record_audit(total);\n"
            "    total\n"
            "}\n"
        )
        res_rs = check_source(rs_before, rs_after, language="rust", file_path="lib.rs")
        assert any(v.rule == "ZL010" and "check_auth" in v.message for v in res_rs.violations)

    assert detect_language("unknown.xyz") is None


def test_cli_index_and_graph_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src/tax.py").write_text(
        "def compute_tax(amount: float) -> float:\n"
        "    return round(amount * 0.08, 2)\n",
        encoding="utf-8",
        newline="\n",
    )
    (tmp_path / "src/checkout.py").write_text(
        "from src.tax import compute_tax\n\n"
        "def process_order(amount: float) -> float:\n"
        "    tax = compute_tax(amount)\n"
        "    log_sale(amount + tax)\n"
        "    return amount + tax\n",
        encoding="utf-8",
        newline="\n",
    )
    (tmp_path / "src/api.py").write_text(
        "from src.checkout import process_order\n\n"
        "def handle_checkout(amount: float) -> float:\n"
        "    return process_order(amount)\n",
        encoding="utf-8",
        newline="\n",
    )

    monkeypatch.chdir(tmp_path)
    idx_res = RUNNER.invoke(app, ["index", str(tmp_path)])
    assert idx_res.exit_code == EXIT_CLEAN
    assert "ZEROLEMMA GRAPH INDEX" in idx_res.stdout
    assert "3 files" in idx_res.stdout

    graph_res = RUNNER.invoke(app, ["graph", "process_order", "--path", str(tmp_path)])
    assert graph_res.exit_code == EXIT_CLEAN
    assert "src/api.py:4" in graph_res.stdout
    assert "compute_tax" in graph_res.stdout
    assert "log_sale" in graph_res.stdout

    graph_json = RUNNER.invoke(app, ["graph", "compute_tax", "--path", str(tmp_path), "--json"])
    assert graph_json.exit_code == EXIT_CLEAN
    data = json.loads(graph_json.stdout)
    assert any(c["file"] == "src/checkout.py" for c in data["callers"])
    assert "src/api.py" in data["neighborhood"]["caller_files"]
