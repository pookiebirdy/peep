# test_v04_ux_and_roblox.py — Python 3.11+, peep (ZeroLemma). Tests for v0.4.0 demo, doctor, and deep Roblox Studio Luau fixes.

from __future__ import annotations

import io
import json
from pathlib import Path

from rich.console import Console
from typer.testing import CliRunner

from zerolemma.cli import EXIT_CLEAN, app
from zerolemma.doctor import run_doctor
from zerolemma.engine import check_source
from zerolemma.game_engines import detect_game_engines, extract_roblox_xml_scripts
from zerolemma.launcher import is_obvious_project_root, run_launcher
from zerolemma.updater import detect_upgrade_command, is_newer_version, run_interactive_update

RUNNER = CliRunner()


def test_luau_long_strings_and_leveled_comments_do_not_trigger_false_syntax_errors() -> None:
    before = (
        "--[=[\n"
        "  Docs with if/then/function keywords inside leveled comment\n"
        "]=]\n"
        "local DIALOG = [[\n"
        "  if you touch this then the function ends\n"
        "]]\n"
        "local TEMPLATE = [=[ function fake() if true then ]=]\n"
        "local function greet(player: Player): string\n"
        "    if not player then return '' end\n"
        "    return DIALOG .. player.Name\n"
        "end\n"
    )
    after = before.replace("return DIALOG .. player.Name", "return DIALOG .. ': ' .. player.Name")
    res = check_source(before, after, language="luau", file_path="Dialog.luau")
    assert res.status == "CLEAN", res.violations


def test_luau_typed_nested_function_params_and_multiline_signatures() -> None:
    before = (
        "local Combat = {}\n"
        "function Combat.bindHit(\n"
        "    player: Player,\n"
        "    callback: (Player, number) -> ()\n"
        "): ()\n"
        "    if not player then return end\n"
        "    callback(player, 10)\n"
        "end\n"
        "function Combat.reset(player: Player): ()\n"
        "    if not player then return end\n"
        "    player:SetAttribute('Combo', 0)\n"
        "end\n"
        "return Combat\n"
    )
    # Clean edit inside multiline typed function passes
    clean_after = before.replace("callback(player, 10)", "callback(player, 15)")
    clean_res = check_source(before, clean_after, language="luau", file_path="Combat.luau")
    assert clean_res.status == "CLEAN", clean_res.violations

    # Deleting multiline typed function is caught by ZL002
    sabotaged_after = (
        "local Combat = {}\n"
        "function Combat.reset(player: Player): ()\n"
        "    if not player then return end\n"
        "    player:SetAttribute('Combo', 0)\n"
        "end\n"
        "return Combat\n"
    )
    bad_res = check_source(before, sabotaged_after, language="luau", file_path="Combat.luau")
    assert bad_res.status == "BLOCKED"
    assert any(v.rule == "ZL002" and "bindHit" in v.symbol for v in bad_res.violations)


def test_luau_inline_ternary_and_single_line_if_statement_pass_clean() -> None:
    before = (
        "local function calcDamage(base: number, isCrit: boolean): number\n"
        "    if base <= 0 then return 0 else return base end\n"
        "end\n"
        "local function bonus(isCrit: boolean, base: number): number\n"
        "    local mult = if isCrit then 2 else 1\n"
        "    return base * mult\n"
        "end\n"
    )
    after = before.replace("local mult = if isCrit then 2 else 1", "local mult = if isCrit then 2.5 else 1")
    res = check_source(before, after, language="luau", file_path="Damage.luau")
    assert res.status == "CLEAN", res.violations


def test_roblox_rbxlx_with_utf8_bom_parses_and_catches_deletion() -> None:
    xml_before = (
        "\ufeff<roblox version=\"4\">\n"
        "  <Item class=\"ServerScriptService\">\n"
        "    <Properties><string name=\"Name\">ServerScriptService</string></Properties>\n"
        "    <Item class=\"Script\">\n"
        "      <Properties>\n"
        "        <string name=\"Name\">Economy</string>\n"
        "        <ProtectedString name=\"Source\"><![CDATA[\n"
        "local function grantCoins(player, amount)\n"
        "    if not player or amount <= 0 then return end\n"
        "    return amount\n"
        "end\n"
        "]]></ProtectedString>\n"
        "      </Properties>\n"
        "    </Item>\n"
        "  </Item>\n"
        "</roblox>\n"
    )
    xml_after = (
        "\ufeff<roblox version=\"4\">\n"
        "  <Item class=\"ServerScriptService\">\n"
        "    <Properties><string name=\"Name\">ServerScriptService</string></Properties>\n"
        "  </Item>\n"
        "</roblox>\n"
    )
    scripts, err = extract_roblox_xml_scripts(xml_before)
    assert err is None
    assert "ServerScriptService/Economy" in scripts
    res = check_source(xml_before, xml_after, file_path="Place.rbxlx")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL002" and "Economy" in v.symbol for v in res.violations)


def test_roblox_deep_subdir_and_binary_mode_detection(tmp_path: Path) -> None:
    # 1. Nested game/ folder with .luau scripts (no root default.project.json)
    nested = tmp_path / "nested_game"
    (nested / "game" / "ServerScriptService").mkdir(parents=True)
    (nested / "game" / "ServerScriptService" / "Main.server.luau").write_text(
        "local function boot() return true end\n", encoding="utf-8"
    )
    engines_nested = detect_game_engines(nested)
    assert len(engines_nested) == 1
    assert engines_nested[0].id == "roblox-studio"
    assert engines_nested[0].workflow_mode == "luau_scripts"
    assert engines_nested[0].binary_rbxl_only is False

    # 2. Binary .rbxl only triggers honest warning in doctor
    binary_proj = tmp_path / "binary_place"
    binary_proj.mkdir()
    (binary_proj / "MyGame.rbxl").write_bytes(b"<roblox!binary")
    report = run_doctor(binary_proj)
    assert any(e.binary_rbxl_only for e in report.engines)
    assert any("binary .rbxl" in w.lower() for w in report.warnings)


def test_cli_demo_python_and_roblox() -> None:
    py_res = RUNNER.invoke(app, ["demo", "--no-mascot"])
    assert py_res.exit_code == EXIT_CLEAN
    assert "BLOCKED" in py_res.stdout
    assert "ZL001" in py_res.stdout
    assert "checkout.py:5 (complete_order)" in py_res.stdout
    assert "restored byte-for-byte" in py_res.stdout

    rb_res = RUNNER.invoke(app, ["demo", "--roblox", "--no-mascot"])
    assert rb_res.exit_code == EXIT_CLEAN
    assert "Roblox Studio" in rb_res.stdout
    assert "BLOCKED" in rb_res.stdout
    assert "Combat.server.luau" in rb_res.stdout


def test_cli_doctor_status_json_and_help_panels(tmp_path: Path) -> None:
    (tmp_path / "default.project.json").write_text('{"name": "Arena"}\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Combat.server.luau").write_text("local function hit() return 1 end\n", encoding="utf-8")

    doc_json = RUNNER.invoke(app, ["doctor", str(tmp_path), "--json"])
    assert doc_json.exit_code == EXIT_CLEAN
    payload = json.loads(doc_json.stdout)
    assert payload["watchable_files"] == 1
    assert any(e["workflow_mode"] == "rojo" for e in payload["engines"])

    status_res = RUNNER.invoke(app, ["status", str(tmp_path), "--no-mascot"])
    assert status_res.exit_code == EXIT_CLEAN
    assert "Project Health" in status_res.stdout
    assert "Roblox Studio" in status_res.stdout

    help_res = RUNNER.invoke(app, ["--help"])
    assert help_res.exit_code == EXIT_CLEAN
    for cmd in ("demo", "doctor", "guard", "watch", "check", "connect"):
        assert cmd in help_res.stdout


def test_launcher_doctor_and_demo_shortcuts(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    # Enter (folder) -> s (doctor) -> d (demo) -> 5 (exit)
    answers = iter(["", "s", "d", "5"])
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=140)
    rc = run_launcher(
        console=con,
        prompt_fn=lambda _: next(answers),
        no_mascot=True,
        initial_dir=tmp_path,
        first_run_setup=False,
    )
    assert rc == 0
    out = buf.getvalue()
    assert "Project Health" in out
    assert "peep DEMO" in out
    assert "restored byte-for-byte" in out


def test_launcher_auto_detects_project_root_and_lets_user_switch_folder_in_menu(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    assert is_obvious_project_root(empty_dir) is False
    assert is_obvious_project_root(Path.home()) is False

    proj_a = tmp_path / "roblox_game"
    proj_a.mkdir()
    (proj_a / "default.project.json").write_text('{"name": "Game"}\n', encoding="utf-8")
    assert is_obvious_project_root(proj_a) is True

    proj_b = tmp_path / "other_app"
    proj_b.mkdir()
    (proj_b / "pyproject.toml").write_text('[project]\nname = "other"\n', encoding="utf-8")
    assert is_obvious_project_root(proj_b) is True

    # Launch directly into proj_a without upfront folder prompt, then switch via [F] -> browse -> proj_b -> [5] Exit
    answers = iter(["f", "b", "5"])
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=140)
    rc = run_launcher(
        console=con,
        prompt_fn=lambda _: next(answers),
        browse_fn=lambda _: proj_b,
        no_mascot=True,
        initial_dir=proj_a,
        first_run_setup=False,
        prompt_folder=False,
    )
    assert rc == 0
    out = buf.getvalue()
    assert "Choose / Change Folder" in out
    assert proj_a.name in out
    assert proj_b.name in out


def test_updater_confirm_yes_no_up_to_date_and_launcher_u(tmp_path: Path) -> None:
    assert is_newer_version("0.5.0", "0.4.0") is True
    assert is_newer_version("0.4.0", "0.4.0") is False
    assert is_newer_version("0.3.9", "0.4.0") is False
    assert detect_upgrade_command("/home/u/.local/pipx/venvs/zerolemma/bin/python") == [
        "pipx",
        "upgrade",
        "zerolemma",
    ]

    # 1. Newer version available + user answers 'n' -> does NOT run upgrade command
    ran_cmds: list[list[str]] = []
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=120)
    res_no = run_interactive_update(
        console=con,
        prompt_fn=lambda _m: "n",
        fetch_latest_fn=lambda: "0.9.0",
        run_cmd_fn=lambda cmd: (ran_cmds.append(cmd) or (0, "ok")),
        current_version="0.4.0",
    )
    assert res_no.status == "cancelled"
    assert ran_cmds == []

    # 2. Newer version available + user presses Enter / 'y' -> auto-updates immediately
    res_yes = run_interactive_update(
        console=con,
        prompt_fn=lambda _m: "y",
        fetch_latest_fn=lambda: "0.9.0",
        run_cmd_fn=lambda cmd: (ran_cmds.append(cmd) or (0, "Successfully installed zerolemma-0.9.0")),
        current_version="0.4.0",
    )
    assert res_yes.status == "updated"
    assert len(ran_cmds) == 1
    assert "zerolemma" in ran_cmds[0]
    assert "UPDATED" in buf.getvalue()

    # 3. Already up to date -> skips upgrade
    res_same = run_interactive_update(
        console=con,
        prompt_fn=lambda _m: "y",
        fetch_latest_fn=lambda: "0.4.0",
        run_cmd_fn=lambda cmd: (ran_cmds.append(cmd) or (0, "ok")),
        current_version="0.4.0",
    )
    assert res_same.status == "up_to_date"
    assert len(ran_cmds) == 1

    # 4. Pressing [U] in launcher prompts Y/n and runs auto-update cleanly
    proj = tmp_path / "app"
    proj.mkdir()
    (proj / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    launcher_cmds: list[list[str]] = []
    answers = iter(["u", "y", "5"])
    lbuf = io.StringIO()
    lcon = Console(file=lbuf, force_terminal=True, no_color=True, highlight=False, width=140)
    rc = run_launcher(
        console=lcon,
        prompt_fn=lambda _: next(answers),
        no_mascot=True,
        initial_dir=proj,
        first_run_setup=False,
        prompt_folder=False,
        update_fetch_fn=lambda: "9.9.9",
        update_run_fn=lambda cmd: (launcher_cmds.append(cmd) or (0, "ok")),
    )
    assert rc == 0
    assert len(launcher_cmds) == 1
    assert "Update peep" in lbuf.getvalue()
    assert "UPDATED" in lbuf.getvalue()


def test_resolve_project_root_never_escapes_into_home_directory(tmp_path: Path) -> None:
    from zerolemma.cli import _resolve_project_root

    sub = tmp_path / "fresh_subdir"
    sub.mkdir()
    resolved = _resolve_project_root(sub)
    assert resolved != Path.home().resolve()
