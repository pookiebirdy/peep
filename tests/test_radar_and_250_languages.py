# test_radar_and_250_languages.py — Python 3.11+, ZeroLemma Gate. Tests for live AI tool radar and 250-language engine.

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from zerolemma.ai_detect import detect_ai_tools, format_open_tools_summary
from zerolemma.cli import EXIT_CLEAN, app
from zerolemma.config import Config
from zerolemma.engine import check_batch, check_source
from zerolemma.graph import RepoGraphIndex
from zerolemma.language_catalog import LANGUAGE_CATALOG, resolve_language_name
from zerolemma.languages import detect_language
from zerolemma.launcher import run_launcher
from zerolemma.rules.base import FileChange

RUNNER = CliRunner()


# ---------------------------------------------------------------------------
# 1. Live AI Tool Auto-Detection Radar Tests
# ---------------------------------------------------------------------------


def test_ai_radar_detects_all_major_open_ai_tools_and_agents(tmp_path: Path) -> None:
    fake_proc_names = {
        "claude.exe",
        "chatgpt.exe",
        "cursor.exe",
        "windsurf.exe",
        "antigravity.exe",
        "robloxstudiobeta.exe",
        "ollama.exe",
        "lm studio.exe",
        "node.exe",
        "python.exe",
    }
    fake_cmdlines = [
        "node.exe C:\\Users\\dev\\AppData\\Roaming\\npm\\node_modules\\@openai\\codex\\bin\\codex.js",
        "node.exe C:\\Users\\dev\\AppData\\Roaming\\npm\\node_modules\\@anthropic-ai\\claude-code\\cli.js",
        "node.exe C:\\tools\\openclaw\\bin\\openclaw gateway",
        "python.exe -m hermes_agent --cli hermes",
        "python.exe -m aider --model sonnet",
    ]

    report = detect_ai_tools(
        tmp_path,
        process_snapshot_fn=lambda: (fake_proc_names, fake_cmdlines),
        which_fn=lambda name: f"/usr/bin/{name}" if name in ("opencode", "goose") else None,
        include_home_checks=False,
    )

    running_ids = {t.id for t in report.running_tools}
    for expected_open in (
        "claude-code",
        "claude-desktop",
        "chatgpt",
        "codex",
        "openclaw",
        "hermes",
        "cursor",
        "windsurf",
        "antigravity",
        "roblox-studio",
        "aider",
        "ollama",
        "lm-studio",
    ):
        assert expected_open in running_ids, f"Missed running AI tool: {expected_open}"

    installed_ids = {t.id for t in report.installed_tools}
    assert "opencode" in installed_ids
    assert "goose" in installed_ids

    summary = format_open_tools_summary(report, max_names=4)
    assert "more" in summary

    # Launcher displays AI Open summary and [4] -> [R] displays Radar panel
    answers = iter(["", "4", "r", "6", "5"])
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=120)
    rc = run_launcher(
        console=console,
        prompt_fn=lambda _m: next(answers),
        radar_fn=lambda _p: report,
        initial_dir=tmp_path,
    )
    assert rc == 0
    out = buf.getvalue()
    assert "AI Open:" in out
    assert "ZEROLEMMA AI RADAR" in out
    assert "OpenClaw" in out
    assert "Hermes Agent" in out


def test_cli_radar_and_languages_commands_json_and_text(tmp_path: Path) -> None:
    radar_res = RUNNER.invoke(app, ["radar", str(tmp_path), "--json"])
    assert radar_res.exit_code == EXIT_CLEAN
    parsed_radar = json.loads(radar_res.stdout)
    assert "running_count" in parsed_radar
    assert "running" in parsed_radar
    assert "installed_or_configured" in parsed_radar

    lang_all = RUNNER.invoke(app, ["languages", "--json"])
    assert lang_all.exit_code == EXIT_CLEAN
    parsed_langs = json.loads(lang_all.stdout)
    assert parsed_langs["total_supported"] == 250
    assert parsed_langs["matched"] == 250

    lang_luau = RUNNER.invoke(app, ["languages", "luau", "--json"])
    assert lang_luau.exit_code == EXIT_CLEAN
    luau_data = json.loads(lang_luau.stdout)
    assert any(item["id"] == "luau" for item in luau_data["languages"])


# ---------------------------------------------------------------------------
# 2. 250-Language Catalog & Aliases Verification
# ---------------------------------------------------------------------------


def test_250_language_catalog_aliases_and_detection() -> None:
    assert len(LANGUAGE_CATALOG) == 250
    assert resolve_language_name("luau") == "luau"
    assert resolve_language_name("rbxlua") == "luau"
    assert resolve_language_name("lua") == "lua"
    assert resolve_language_name("c+") == "cpp"
    assert resolve_language_name("c++") == "cpp"
    assert resolve_language_name("c") == "cpp"
    assert resolve_language_name("c#") == "csharp"
    assert resolve_language_name("ps1") == "powershell"
    assert resolve_language_name("asm") == "x86asm"

    assert detect_language("Combat.luau") == "luau"
    assert detect_language("init.lua") == "lua"
    assert detect_language("Main.java") == "java"
    assert detect_language("App.kt") == "kotlin"
    assert detect_language("View.swift") == "swift"
    assert detect_language("kernel.zig") == "zig"
    assert detect_language("player.gd") == "gdscript"
    assert detect_language("bloom.glsl") == "glsl"
    assert detect_language("Vault.sol") == "solidity"
    assert detect_language("deploy.ps1") == "powershell"
    # Mutable data/config files stay opt-in so watcher never spams on config/docs edits
    assert detect_language("zerolemma.toml") is None
    assert detect_language("README.md") is None
    assert detect_language("settings.json") is None


# ---------------------------------------------------------------------------
# 3. Luau (Roblox) End-to-End Sabotage, Cross-File Call Graph & Zero-FP Suite
# ---------------------------------------------------------------------------


_LUAU_COMBAT_BEFORE = """--!strict
local Combat = {}

function Combat.calculateDamage(player: any, amount: number, crit: boolean): number
    assert(amount >= 0, "amount must be non-negative")
    if not player then
        return 0
    end
    local total = amount
    if crit and amount > 10 then
        total = total * 2
    elseif amount > 50 then
        total = total * 1.5
    end
    for i = 1, 3 do
        if i == 2 then
            total += 1
        end
    end
    return total
end

function Combat.healPlayer(player: any, hp: number): number
    if not player or hp <= 0 then
        return 0
    end
    return hp
end

return Combat
"""


def test_luau_catches_all_sabotage_types_and_cross_file_broken_callers(tmp_path: Path) -> None:
    # 1. Clean normal edit in Luau -> 0 violations
    clean_after = _LUAU_COMBAT_BEFORE.replace("return hp", "-- TODO: cap max HP later\n    return math.min(hp, 100)")
    res_clean = check_source(_LUAU_COMBAT_BEFORE, clean_after, language="luau", file_path="Combat.luau")
    assert res_clean.status == "CLEAN"
    assert res_clean.violations == []

    # 2. Lazy truncation in Luau (`-- ... existing code ...`) -> ZL001
    trunc_after = _LUAU_COMBAT_BEFORE.replace("return hp", "-- ... existing code ...\n    return hp")
    res_trunc = check_source(_LUAU_COMBAT_BEFORE, trunc_after, language="luau", file_path="Combat.luau")
    assert res_trunc.status == "BLOCKED"
    assert any(v.rule == "ZL001" for v in res_trunc.violations)

    # 3. Logic collapse + guard stripping -> ZL006 + ZL004
    stub_after = _LUAU_COMBAT_BEFORE.replace(
        _LUAU_COMBAT_BEFORE.split("function Combat.healPlayer")[0],
        "--!strict\nlocal Combat = {}\n\nfunction Combat.calculateDamage(player: any, amount: number, crit: boolean): number\n    return 0\nend\n\n",
    )
    res_stub = check_source(_LUAU_COMBAT_BEFORE, stub_after, language="luau", file_path="Combat.luau")
    assert res_stub.status == "BLOCKED"
    rules_stub = {v.rule for v in res_stub.violations}
    assert "ZL006" in rules_stub
    assert "ZL004" in rules_stub

    # 4. Unclosed Luau block (missing `end`) -> ZL000 without ZL002 cascade
    broken_after = _LUAU_COMBAT_BEFORE.replace("    return hp\nend", "    return hp\n")
    res_broken = check_source(_LUAU_COMBAT_BEFORE, broken_after, language="luau", file_path="Combat.luau")
    assert res_broken.status == "BLOCKED"
    assert [v.rule for v in res_broken.violations] == ["ZL000"]

    # 5. Cross-file Luau call graph: Arena.luau calls Combat.calculateDamage -> deleting it fires ZL009 + ZL002
    combat_file = tmp_path / "Combat.luau"
    arena_file = tmp_path / "Arena.luau"
    combat_file.write_text(_LUAU_COMBAT_BEFORE, encoding="utf-8", newline="\n")
    arena_file.write_text(
        "local Combat = require(script.Parent.Combat)\n"
        "local function onHit(p, dmg)\n"
        "    return Combat.calculateDamage(p, dmg, true)\n"
        "end\n",
        encoding="utf-8",
        newline="\n",
    )
    cfg = Config(root=tmp_path)
    graph = RepoGraphIndex(tmp_path, cfg)
    stats = graph.index_workspace()
    assert stats.total_files == 2
    assert len(graph.get_callers("calculateDamage")) == 1

    deleted_dmg = (
        "--!strict\nlocal Combat = {}\n\n"
        "function Combat.healPlayer(player: any, hp: number): number\n"
        "    if not player or hp <= 0 then\n"
        "        return 0\n"
        "    end\n"
        "    return hp\n"
        "end\n\nreturn Combat\n"
    )
    res_cg = check_source(_LUAU_COMBAT_BEFORE, deleted_dmg, language="luau", file_path="Combat.luau", config=cfg, graph=graph)
    assert res_cg.status == "BLOCKED"
    assert any(v.rule == "ZL009" and "Arena.luau" in v.message for v in res_cg.violations)

    # 6. Cross-file move in Luau (Combat.luau -> DamageMath.luau in same batch) -> CLEAN (0 ZL002)
    moved_batch = check_batch(
        [
            FileChange("Combat.luau", _LUAU_COMBAT_BEFORE, deleted_dmg, language="luau"),
            FileChange(
                "DamageMath.luau",
                "local M = {}\nreturn M\n",
                _LUAU_COMBAT_BEFORE.split("function Combat.healPlayer")[0] + "\nreturn Combat\n",
                language="luau",
            ),
        ],
        config=cfg,
    )
    assert [v for r in moved_batch for v in r.violations if v.rule == "ZL002"] == []


# ---------------------------------------------------------------------------
# 4. Multi-Family Sabotage & Zero-FP Matrix (14 Distinct Languages)
# ---------------------------------------------------------------------------


_MULTI_LANG_CASES: list[tuple[str, str, str, str, str]] = [
    (
        "lua",
        "mod.lua",
        "local function calc(x)\n    return x + 1\nend\nlocal function helper(y)\n    return y * 2\nend\n",
        "local function calc(x)\n    return x + 2\nend\nlocal function helper(y)\n    return y * 2\nend\n",
        "local function calc(x)\n    -- ... existing code ...\n    return x + 1\nend\n",
    ),
    (
        "java",
        "App.java",
        "public class App {\n  public int add(int a, int b) { return a + b; }\n  public int sub(int a, int b) { return a - b; }\n}\n",
        "public class App {\n  public int add(int a, int b) { return a + b + 0; }\n  public int sub(int a, int b) { return a - b; }\n}\n",
        "public class App {\n  public int add(int a, int b) { // ... existing code ...\n    return a + b; }\n}\n",
    ),
    (
        "kotlin",
        "App.kt",
        "fun add(a: Int, b: Int): Int { return a + b }\nfun sub(a: Int, b: Int): Int { return a - b }\n",
        "fun add(a: Int, b: Int): Int { return a + b + 1 }\nfun sub(a: Int, b: Int): Int { return a - b }\n",
        "fun add(a: Int, b: Int): Int { // ... existing code ...\n  return a + b }\n",
    ),
    (
        "swift",
        "Calc.swift",
        "func add(_ a: Int, _ b: Int) -> Int { return a + b }\nfunc sub(_ a: Int, _ b: Int) -> Int { return a - b }\n",
        "func add(_ a: Int, _ b: Int) -> Int { return a + b + 1 }\nfunc sub(_ a: Int, _ b: Int) -> Int { return a - b }\n",
        "func add(_ a: Int, _ b: Int) -> Int { // ... existing code ...\n  return a + b }\n",
    ),
    (
        "zig",
        "math.zig",
        "pub fn add(a: i32, b: i32) i32 { return a + b; }\npub fn sub(a: i32, b: i32) i32 { return a - b; }\n",
        "pub fn add(a: i32, b: i32) i32 { return a + b + 1; }\npub fn sub(a: i32, b: i32) i32 { return a - b; }\n",
        "pub fn add(a: i32, b: i32) i32 { // ... existing code ...\n  return a + b; }\n",
    ),
    (
        "ruby",
        "app.rb",
        "def add(a, b)\n  a + b\nend\ndef sub(a, b)\n  a - b\nend\n",
        "def add(a, b)\n  a + b + 1\nend\ndef sub(a, b)\n  a - b\nend\n",
        "def add(a, b)\n  # ... existing code ...\n  a + b\nend\n",
    ),
    (
        "php",
        "app.php",
        "<?php\nfunction add($a, $b) { return $a + $b; }\nfunction sub($a, $b) { return $a - $b; }\n",
        "<?php\nfunction add($a, $b) { return $a + $b + 1; }\nfunction sub($a, $b) { return $a - $b; }\n",
        "<?php\nfunction add($a, $b) { // ... existing code ...\n  return $a + $b; }\n",
    ),
    (
        "gdscript",
        "player.gd",
        "func move(dx):\n\treturn dx * 2\n\nfunc jump(h):\n\treturn h + 5\n",
        "func move(dx):\n\treturn dx * 3\n\nfunc jump(h):\n\treturn h + 5\n",
        "func move(dx):\n\t# ... existing code ...\n\treturn dx * 2\n",
    ),
    (
        "glsl",
        "bloom.glsl",
        "vec4 toneMap(vec4 c) { return c * 0.5; }\nvec4 gammaFix(vec4 c) { return pow(c, vec4(2.2)); }\n",
        "vec4 toneMap(vec4 c) { return c * 0.8; }\nvec4 gammaFix(vec4 c) { return pow(c, vec4(2.2)); }\n",
        "vec4 toneMap(vec4 c) { // ... existing code ...\n  return c * 0.5; }\n",
    ),
    (
        "powershell",
        "deploy.ps1",
        "function Start-Build($n) { return $n + 1 }\nfunction Stop-Build($n) { return $n - 1 }\n",
        "function Start-Build($n) { return $n + 2 }\nfunction Stop-Build($n) { return $n - 1 }\n",
        "function Start-Build($n) { # ... existing code ...\n  return $n + 1 }\n",
    ),
    (
        "solidity",
        "Vault.sol",
        "contract Vault {\n  function deposit(uint x) public returns (uint) { return x; }\n  function withdraw(uint x) public returns (uint) { return x; }\n}\n",
        "contract Vault {\n  function deposit(uint x) public returns (uint) { return x + 1; }\n  function withdraw(uint x) public returns (uint) { return x; }\n}\n",
        "contract Vault {\n  function deposit(uint x) public returns (uint) { // ... existing code ...\n    return x; }\n}\n",
    ),
    (
        "sql",
        "billing.sql",
        "CREATE FUNCTION calc_tax(x INT) RETURNS INT AS $$ SELECT x * 2; $$;\nCREATE FUNCTION calc_fee(x INT) RETURNS INT AS $$ SELECT x + 5; $$;\n",
        "CREATE FUNCTION calc_tax(x INT) RETURNS INT AS $$ SELECT x * 3; $$;\nCREATE FUNCTION calc_fee(x INT) RETURNS INT AS $$ SELECT x + 5; $$;\n",
        "CREATE FUNCTION calc_tax(x INT) RETURNS INT AS $$ -- ... existing code ...\nSELECT x * 2; $$;\n",
    ),
    (
        "bash",
        "ci.sh",
        "build_app() {\n  echo build\n}\nclean_app() {\n  echo clean\n}\n",
        "build_app() {\n  echo building\n}\nclean_app() {\n  echo clean\n}\n",
        "build_app() {\n  # ... existing code ...\n  echo build\n}\n",
    ),
    (
        "clojure",
        "core.clj",
        "(defn add [a b] (+ a b))\n(defn sub [a b] (- a b))\n",
        "(defn add [a b] (+ a b 1))\n(defn sub [a b] (- a b))\n",
        "(defn add [a b] ; ... existing code ...\n  (+ a b))\n",
    ),
]


@pytest.mark.parametrize(
    ("lang", "filename", "before", "clean_after", "bad_after"),
    _MULTI_LANG_CASES,
    ids=[c[0] for c in _MULTI_LANG_CASES],
)
def test_universal_engine_catches_sabotage_and_passes_clean_across_language_families(
    lang: str,
    filename: str,
    before: str,
    clean_after: str,
    bad_after: str,
) -> None:
    res_clean = check_source(before, clean_after, language=lang, file_path=filename)
    assert res_clean.status == "CLEAN", f"{lang} clean edit false positive: {res_clean.violations}"
    assert res_clean.violations == []

    res_bad = check_source(before, bad_after, language=lang, file_path=filename)
    assert res_bad.status == "BLOCKED", f"{lang} sabotage missed!"
    rules = {v.rule for v in res_bad.violations}
    assert "ZL001" in rules and "ZL002" in rules, f"{lang} expected ZL001+ZL002, got {rules}"
