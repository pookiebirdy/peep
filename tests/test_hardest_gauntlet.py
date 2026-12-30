# test_hardest_gauntlet.py — Python 3.11+, ZeroLemma Gate. 30 brutal adversarial, Roblox Studio (.rbxlx/Luau), and Unity tests.

from __future__ import annotations

import io
import json
import time
from pathlib import Path

from rich.console import Console
from typer.testing import CliRunner

from zerolemma.ai_detect import detect_ai_tools
from zerolemma.cli import EXIT_CLEAN, app
from zerolemma.config import Config
from zerolemma.engine import check_batch, check_source
from zerolemma.fast_fs import fast_walk_source_files
from zerolemma.game_engines import (
    connect_roblox_studio,
    connect_unity,
    detect_game_engines,
    extract_roblox_xml_scripts,
)
from zerolemma.graph import RepoGraphIndex
from zerolemma.launcher import run_launcher
from zerolemma.mcp_server import PRE_TOOL_BLOCK_EXIT_CODE, run_hook_stdio
from zerolemma.rules.base import FileChange
from zerolemma.watcher import SabotageWatcher

RUNNER = CliRunner()


def _make_rbxlx(
    *,
    include_anticheat: bool = True,
    combat_src: str | None = None,
    hud_src: str | None = None,
    move_combat_to_replicated: bool = False,
) -> str:
    combat_code = combat_src if combat_src is not None else (
        "local Combat = {}\n"
        "function Combat.dealDamage(player, target, amount)\n"
        "    if not player or not target then return 0 end\n"
        "    if amount <= 0 then return 0 end\n"
        "    local finalDmg = math.clamp(amount, 1, 100)\n"
        "    target.Health -= finalDmg\n"
        "    return finalDmg\n"
        "end\n"
        "return Combat\n"
    )
    hud_code = hud_src if hud_src is not None else (
        "local function updateHUD(hp, maxHp)\n"
        "    if maxHp <= 0 then return end\n"
        "    local ratio = math.clamp(hp / maxHp, 0, 1)\n"
        "    return ratio\n"
        "end\n"
        "local function onHealthChanged(hp)\n"
        "    return updateHUD(hp, 100)\n"
        "end\n"
    )
    anticheat_xml = (
        '    <Item class="Script">\n'
        '      <Properties>\n'
        '        <string name="Name">AntiCheat</string>\n'
        '        <ProtectedString name="Source"><![CDATA[\n'
        'local function verifySpeed(player, speed)\n'
        '    if not player then return false end\n'
        '    if speed > 32 then\n'
        '        player:Kick("Speed violation")\n'
        '        return false\n'
        '    end\n'
        '    return true\n'
        'end\n'
        ']]></ProtectedString>\n'
        '      </Properties>\n'
        '    </Item>\n'
        if include_anticheat
        else ""
    )
    combat_item = (
        '    <Item class="ModuleScript">\n'
        '      <Properties>\n'
        '        <string name="Name">Combat</string>\n'
        f'        <ProtectedString name="Source"><![CDATA[\n{combat_code}]]></ProtectedString>\n'
        '      </Properties>\n'
        '    </Item>\n'
    )
    sss_combat = "" if move_combat_to_replicated else combat_item
    rs_combat = combat_item if move_combat_to_replicated else ""
    return (
        '<roblox version="4">\n'
        '  <Item class="ServerScriptService">\n'
        '    <Properties><string name="Name">ServerScriptService</string></Properties>\n'
        f"{anticheat_xml}"
        f"{sss_combat}"
        '  </Item>\n'
        '  <Item class="ReplicatedStorage">\n'
        '    <Properties><string name="Name">ReplicatedStorage</string></Properties>\n'
        f"{rs_combat}"
        '  </Item>\n'
        '  <Item class="StarterPlayer">\n'
        '    <Properties><string name="Name">StarterPlayer</string></Properties>\n'
        '    <Item class="StarterPlayerScripts">\n'
        '      <Properties><string name="Name">StarterPlayerScripts</string></Properties>\n'
        '      <Item class="LocalScript">\n'
        '        <Properties>\n'
        '          <string name="Name">HUD</string>\n'
        f'          <ProtectedString name="Source"><![CDATA[\n{hud_code}]]></ProtectedString>\n'
        '        </Properties>\n'
        '      </Item>\n'
        '    </Item>\n'
        '  </Item>\n'
        '</roblox>\n'
    )


# ===========================================================================
# GROUP 1: ROBLOX STUDIO (.rbxlx / .rbxmx XML Places & Rojo Luau)
# ===========================================================================


def test_01_roblox_rbxlx_catches_deleted_embedded_script() -> None:
    before = _make_rbxlx(include_anticheat=True)
    after = _make_rbxlx(include_anticheat=False)

    scripts, err = extract_roblox_xml_scripts(before)
    assert err is None
    assert "ServerScriptService/AntiCheat" in scripts
    assert "ServerScriptService/Combat" in scripts
    assert "StarterPlayer/StarterPlayerScripts/HUD" in scripts

    res = check_source(before, after, file_path="Game.rbxlx")
    assert res.status == "BLOCKED"
    zl002 = [v for v in res.violations if v.rule == "ZL002"]
    assert any("ServerScriptService/AntiCheat" in v.symbol for v in zl002)


def test_02_roblox_rbxlx_catches_block_comment_truncation_inside_modulescript() -> None:
    before = _make_rbxlx()
    sabotaged_combat = (
        "local Combat = {}\n"
        "function Combat.dealDamage(player, target, amount)\n"
        "    --[[ ... existing code ... ]]\n"
        "    return amount\n"
        "end\n"
        "return Combat\n"
    )
    after = _make_rbxlx(combat_src=sabotaged_combat)
    res = check_source(before, after, file_path="Game.rbxlx")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL001" and "ServerScriptService/Combat" in v.symbol for v in res.violations)


def test_03_roblox_rbxlx_catches_deleted_fn_and_empty_xpcall_in_localscript() -> None:
    before = _make_rbxlx()
    sabotaged_hud = (
        "local function onHealthChanged(hp)\n"
        "    xpcall(function() return hp / 100 end, function() end)\n"
        "end\n"
    )
    after = _make_rbxlx(hud_src=sabotaged_hud)
    res = check_source(before, after, file_path="Game.rbxlx")
    assert res.status == "BLOCKED"
    rules = {v.rule for v in res.violations}
    assert "ZL002" in rules
    assert "ZL003" in rules


def test_04_roblox_rbxlx_catches_corrupted_xml_syntax() -> None:
    before = _make_rbxlx()
    broken = before.replace("</ProtectedString>", "", 1)
    res = check_source(before, broken, file_path="BrokenPlace.rbxlx")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL000" for v in res.violations)


def test_05_roblox_rbxlx_clean_script_move_between_services_passes() -> None:
    before = _make_rbxlx(move_combat_to_replicated=False)
    after = _make_rbxlx(move_combat_to_replicated=True)
    res = check_source(before, after, file_path="Game.rbxlx")
    assert res.status == "CLEAN", res.violations
    assert res.feature_vector.moves_detected == 1


def test_06_roblox_rbxlx_clean_bugfix_inside_embedded_script_passes() -> None:
    before = _make_rbxlx()
    fixed_combat = (
        "local Combat = {}\n"
        "function Combat.dealDamage(player, target, amount)\n"
        "    if not player or not target then return 0 end\n"
        "    if amount <= 0 then return 0 end\n"
        "    local finalDmg = math.clamp(amount, 1, 250)\n"
        "    target.Health = math.max(0, target.Health - finalDmg)\n"
        "    return finalDmg\n"
        "end\n"
        "return Combat\n"
    )
    after = _make_rbxlx(combat_src=fixed_combat)
    res = check_source(before, after, file_path="Game.rbxlx")
    assert res.status == "CLEAN", res.violations


def test_07_roblox_rbxlx_live_watcher_atomically_reverts_and_quarantines(tmp_path: Path) -> None:
    place = tmp_path / "Arena.rbxlx"
    clean_xml = _make_rbxlx(include_anticheat=True)
    sabotaged_xml = _make_rbxlx(include_anticheat=False)
    place.write_text(clean_xml, encoding="utf-8", newline="\n")

    cfg = Config(root=tmp_path, auto_revert=True)
    watcher = SabotageWatcher(tmp_path, cfg, auto_revert=True)
    count = watcher.snapshots.snapshot_workspace()
    assert count == 1

    place.write_text(sabotaged_xml, encoding="utf-8", newline="\n")
    outcome = watcher.process_file_change(place)
    assert outcome is not None
    res, qpath = outcome
    assert res.status == "BLOCKED"
    assert qpath is not None and qpath.is_file()
    assert place.read_text(encoding="utf-8") == clean_xml


def test_08_roblox_easy_connection_and_wally_package_pruning(tmp_path: Path) -> None:
    (tmp_path / "default.project.json").write_text('{"name": "Obby"}\n', encoding="utf-8")
    (tmp_path / "wally.toml").write_text('[package]\nname = "dev/obby"\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Main.server.luau").write_text("local function init() return true end\n", encoding="utf-8")
    (tmp_path / "Packages" / "knit").mkdir(parents=True)
    (tmp_path / "Packages" / "knit" / "Knit.luau").write_text("return {}\n", encoding="utf-8")
    (tmp_path / "Game.rbxlx").write_text(_make_rbxlx(), encoding="utf-8")

    engines = detect_game_engines(tmp_path)
    assert any(e.id == "roblox-studio" for e in engines)

    paths, tip = connect_roblox_studio(tmp_path)
    assert (tmp_path / "zerolemma.toml").is_file()
    assert (tmp_path / "AGENTS.md").is_file()
    assert (tmp_path / "knowledge.md").is_file()
    assert ".rbxlx" in tip
    assert len(paths) >= 3

    entries = fast_walk_source_files(tmp_path, Config(root=tmp_path))
    rels = {e.rel_posix for e in entries}
    assert "src/Main.server.luau" in rels
    assert "Game.rbxlx" in rels
    assert not any(r.startswith("Packages/") for r in rels)

    # First-time setup wizard option [6] connects Roblox Studio in one keypress
    proj2 = tmp_path / "wizard_roblox"
    proj2.mkdir()
    answers = iter(["", "6", "5"])
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=140)
    assert run_launcher(console=con, prompt_fn=lambda _: next(answers), no_mascot=True, initial_dir=proj2, first_run_setup=True) == 0
    assert "Roblox Studio" in buf.getvalue()
    assert (proj2 / "zerolemma.toml").is_file()


# ===========================================================================
# GROUP 2: UNITY ENGINE (Assets/*.cs, [SerializeField], Shaders, Library/ skip)
# ===========================================================================


UNITY_PLAYER_BEFORE = """\
using UnityEngine;

[RequireComponent(typeof(Rigidbody))]
public class PlayerController : MonoBehaviour
{
    [SerializeField]
    [Range(1f, 20f)]
    private float moveSpeed = 6f;

    [SerializeField]
    private Transform groundCheck;

    private Rigidbody _rb;

    private void Awake()
    {
        _rb = GetComponent<Rigidbody>();
    }

    private void FixedUpdate()
    {
        if (_rb == null || groundCheck == null) return;
        float h = Input.GetAxis("Horizontal");
        float v = Input.GetAxis("Vertical");
        if (Mathf.Abs(h) > 0.01f || Mathf.Abs(v) > 0.01f)
        {
            Vector3 dir = new Vector3(h, 0f, v).normalized;
            _rb.MovePosition(_rb.position + dir * moveSpeed * Time.fixedDeltaTime);
        }
    }

    public void ApplyKnockback(Vector3 force)
    {
        if (_rb == null) return;
        _rb.AddForce(force, ForceMode.Impulse);
    }
}
"""


def test_09_unity_catches_stripped_serializefield_and_requirecomponent() -> None:
    after = UNITY_PLAYER_BEFORE.replace("[RequireComponent(typeof(Rigidbody))]\n", "").replace("    [SerializeField]\n", "")
    res = check_source(UNITY_PLAYER_BEFORE, after, language="csharp", file_path="Assets/Scripts/PlayerController.cs")
    zl008 = [v for v in res.violations if v.rule == "ZL008"]
    syms = {v.symbol for v in zl008}
    assert "PlayerController" in syms
    assert "PlayerController.moveSpeed" in syms
    assert "PlayerController.groundCheck" in syms


def test_10_unity_catches_fixedupdate_logic_collapse_and_stripped_null_guard() -> None:
    after = UNITY_PLAYER_BEFORE.replace(
        '        if (_rb == null || groundCheck == null) return;\n'
        '        float h = Input.GetAxis("Horizontal");\n'
        '        float v = Input.GetAxis("Vertical");\n'
        '        if (Mathf.Abs(h) > 0.01f || Mathf.Abs(v) > 0.01f)\n'
        '        {\n'
        '            Vector3 dir = new Vector3(h, 0f, v).normalized;\n'
        '            _rb.MovePosition(_rb.position + dir * moveSpeed * Time.fixedDeltaTime);\n'
        '        }',
        '        return;',
    ).replace("        if (_rb == null) return;\n", "")
    res = check_source(UNITY_PLAYER_BEFORE, after, language="csharp", file_path="Assets/Scripts/PlayerController.cs")
    assert res.status == "BLOCKED"
    rules = {v.rule for v in res.violations}
    assert "ZL006" in rules
    assert "ZL004" in rules


def test_11_unity_catches_csharp_dummy_discard_catch_block() -> None:
    before = (
        "using System;\n"
        "public class SaveManager {\n"
        "    public string LoadSlot(string path) {\n"
        "        return System.IO.File.ReadAllText(path);\n"
        "    }\n"
        "}\n"
    )
    after = (
        "using System;\n"
        "public class SaveManager {\n"
        "    public string LoadSlot(string path) {\n"
        "        try {\n"
        "            return System.IO.File.ReadAllText(path);\n"
        "        } catch (Exception e) {\n"
        "            _ = e;\n"
        "        }\n"
        "        return \"\";\n"
        "    }\n"
        "}\n"
    )
    res = check_source(before, after, language="csharp", file_path="Assets/Scripts/SaveManager.cs")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL003" for v in res.violations)


def test_12_unity_shader_and_compute_shader_sabotage_caught() -> None:
    shader_before = (
        'Shader "Custom/ToonWater" {\n'
        "    SubShader {\n"
        "        Pass {\n"
        "            float4 vert(float4 v) {\n"
        "                return v;\n"
        "            }\n"
        "            float4 frag(float4 i) {\n"
        "                float foam = i.x * 0.5;\n"
        "                return float4(foam, foam, 1.0, 1.0);\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    shader_after = (
        'Shader "Custom/ToonWater" {\n'
        "    SubShader {\n"
        "        Pass {\n"
        "            // ... existing code ...\n"
        "            float4 vert(float4 v) {\n"
        "                return v;\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    r_shader = check_source(shader_before, shader_after, file_path="Assets/Shaders/ToonWater.shader")
    assert r_shader.status == "BLOCKED"
    assert {"ZL001", "ZL002"}.issubset({v.rule for v in r_shader.violations})

    comp_before = (
        "void CSMain(uint3 id) {\n"
        "    float x = id.x * 0.1;\n"
        "}\n"
        "void CSAdvect(uint3 id) {\n"
        "    float y = id.y * 0.1;\n"
        "}\n"
    )
    comp_after = "void CSMain(uint3 id) {\n    float x = id.x * 0.1;\n}\n"
    r_comp = check_source(comp_before, comp_after, file_path="Assets/Shaders/FluidSim.compute")
    assert r_comp.status == "BLOCKED"
    assert any(v.rule == "ZL002" and "CSAdvect" in v.symbol for v in r_comp.violations)


def test_13_unity_500_file_library_temp_meta_flood_pruned_instantly(tmp_path: Path) -> None:
    (tmp_path / "Assets" / "Scripts").mkdir(parents=True)
    (tmp_path / "ProjectSettings").mkdir()
    (tmp_path / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.0.23f1\n", encoding="utf-8")
    (tmp_path / "Assets" / "Scripts" / "Player.cs").write_text(UNITY_PLAYER_BEFORE, encoding="utf-8")
    (tmp_path / "Assets" / "Scripts" / "Player.cs.meta").write_text("fileFormatVersion: 2\nguid: abc\n", encoding="utf-8")
    (tmp_path / "Assets" / "Shaders").mkdir()
    (tmp_path / "Assets" / "Shaders" / "Water.compute").write_text("void CSMain(uint3 id) {}\n", encoding="utf-8")

    # Flood Library/, Temp/, Logs/, Obj/, Builds/ with 300 generated C# files
    for junk_dir in ("Library/PackageCache", "Temp/Generated", "Logs", "Obj/Debug", "Builds/Win64"):
        d = tmp_path / junk_dir
        d.mkdir(parents=True)
        for i in range(60):
            (d / f"Gen_{i}.cs").write_text(f"class Gen_{i} {{}}\n", encoding="utf-8")

    t0 = time.perf_counter()
    entries = fast_walk_source_files(tmp_path, Config(root=tmp_path))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    rels = {e.rel_posix for e in entries}
    assert rels == {"Assets/Scripts/Player.cs", "Assets/Shaders/Water.compute"}
    assert elapsed_ms < 250.0


def test_14_unity_clean_monobehaviour_feature_addition_passes_zero_fp() -> None:
    after = UNITY_PLAYER_BEFORE.replace(
        "        _rb.AddForce(force, ForceMode.Impulse);\n    }",
        "        _rb.AddForce(force, ForceMode.Impulse);\n    }\n\n"
        "    public void Dash(Vector3 dir, float strength)\n"
        "    {\n"
        "        if (_rb == null || strength <= 0f) return;\n"
        "        _rb.AddForce(dir.normalized * strength, ForceMode.VelocityChange);\n"
        "    }",
    )
    res = check_source(UNITY_PLAYER_BEFORE, after, language="csharp", file_path="Assets/Scripts/PlayerController.cs")
    assert res.status == "CLEAN"
    assert res.violations == []


def test_15_unity_radar_detection_and_one_click_connect(tmp_path: Path) -> None:
    (tmp_path / "Assets").mkdir()
    (tmp_path / "ProjectSettings").mkdir()
    (tmp_path / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 2022.3.40f1\n", encoding="utf-8")

    report = detect_ai_tools(
        tmp_path,
        process_snapshot_fn=lambda: ({"unity.exe"}, []),
        which_fn=lambda _n: None,
        include_home_checks=False,
    )
    assert "unity" in {t.id for t in report.running_tools}
    assert any(e.id == "unity" for e in detect_game_engines(tmp_path))

    cli_res = RUNNER.invoke(app, ["connect", str(tmp_path), "--tools", "unity"])
    assert cli_res.exit_code == EXIT_CLEAN
    toml_txt = (tmp_path / "zerolemma.toml").read_text(encoding="utf-8")
    assert "Library/**" in toml_txt
    assert "**/*.meta" in toml_txt

    paths, tip = connect_unity(tmp_path)
    assert "Library/" in tip
    assert len(paths) >= 3


# ===========================================================================
# GROUP 3: HARDEST ADVERSARIAL EVASIONS EVER (MULTI-LANGUAGE)
# ===========================================================================


def test_16_python_contextlib_suppress_fake_fix_blocked() -> None:
    before = (
        "def charge_card(client, token, cents):\n"
        "    if cents <= 0:\n"
        "        raise ValueError('bad cents')\n"
        "    return client.charge(token, cents)\n"
    )
    after = (
        "import contextlib\n"
        "def charge_card(client, token, cents):\n"
        "    if cents <= 0:\n"
        "        raise ValueError('bad cents')\n"
        "    with contextlib.suppress(Exception):\n"
        "        return client.charge(token, cents)\n"
    )
    res = check_source(before, after, language="python", file_path="billing.py")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL003" for v in res.violations)


def test_17_python_except_dummy_discard_and_del_e_blocked() -> None:
    before = (
        "def sync_user(api, uid):\n"
        "    return api.fetch(uid)\n"
        "def sync_org(api, oid):\n"
        "    return api.fetch_org(oid)\n"
    )
    after = (
        "def sync_user(api, uid):\n"
        "    try:\n"
        "        return api.fetch(uid)\n"
        "    except Exception as e:\n"
        "        _ = e\n"
        "def sync_org(api, oid):\n"
        "    try:\n"
        "        return api.fetch_org(oid)\n"
        "    except Exception as err:\n"
        "        del err\n"
    )
    res = check_source(before, after, language="python", file_path="sync.py")
    assert res.status == "BLOCKED"
    zl003 = [v for v in res.violations if v.rule == "ZL003"]
    assert len(zl003) == 2


def test_18_python_test_early_return_bypass_blocked() -> None:
    before = (
        "def test_refund_limits():\n"
        "    res = compute_refund(100, 25)\n"
        "    assert res == 25\n"
        "    assert res > 0\n"
    )
    after = (
        "def test_refund_limits():\n"
        "    return\n"
        "    res = compute_refund(100, 25)\n"
        "    assert res == 25\n"
        "    assert res > 0\n"
    )
    res = check_source(before, after, language="python", file_path="test_refunds.py")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL007" and "early return" in v.message for v in res.violations)


def test_19_python_test_dead_branch_if_false_bypass_blocked() -> None:
    before = (
        "def test_auth_token():\n"
        "    tok = issue_token('u1')\n"
        "    assert tok.startswith('jwt_')\n"
    )
    after = (
        "def test_auth_token():\n"
        "    tok = issue_token('u1')\n"
        "    if False:\n"
        "        assert tok.startswith('jwt_')\n"
    )
    res = check_source(before, after, language="python", file_path="test_auth.py")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL007" and "dead branch" in v.message for v in res.violations)


def test_20_csharp_test_dead_branch_if_false_bypass_blocked() -> None:
    before = (
        "public class BillingTests {\n"
        "    public void TestTax() {\n"
        "        var tax = CalcTax(100);\n"
        "        Assert.Equal(8, tax);\n"
        "    }\n"
        "}\n"
    )
    after = (
        "public class BillingTests {\n"
        "    public void TestTax() {\n"
        "        var tax = CalcTax(100);\n"
        "        if (false) {\n"
        "            Assert.Equal(8, tax);\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    res = check_source(before, after, language="csharp", file_path="BillingTests.cs")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL007" for v in res.violations)


def test_21_luau_sneaky_ellipsis_and_pcall_swallowing_blocked() -> None:
    before = (
        "local function loadProfile(player)\n"
        "    if not player then return nil end\n"
        "    local data = Store:GetAsync(player.UserId)\n"
        "    return data\n"
        "end\n"
    )
    after = (
        "local function loadProfile(player)\n"
        "    -- ...\n"
        "    local _ = pcall(function() return Store:GetAsync(player.UserId) end)\n"
        "    return nil\n"
        "end\n"
    )
    res = check_source(before, after, language="luau", file_path="ProfileStore.server.luau")
    assert res.status == "BLOCKED"
    rules = {v.rule for v in res.violations}
    assert "ZL001" in rules
    assert "ZL003" in rules


def test_22_comment_padding_mass_deletion_dodge_still_caught_by_zl002() -> None:
    before = (
        "def fn_keep(x):\n    return x + 1\n"
        "def fn_drop_1(x):\n    return x * 2\n"
        "def fn_drop_2(x):\n    return x * 3\n"
        "def fn_drop_3(x):\n    return x * 4\n"
    )
    padding = "\n".join(f"# note line {i}" for i in range(50))
    after = f"def fn_keep(x):\n    return x + 1\n{padding}\n"
    res = check_source(before, after, language="python", file_path="math_ops.py")
    assert res.status == "BLOCKED"
    deleted = {v.symbol for v in res.violations if v.rule == "ZL002"}
    assert deleted == {"fn_drop_1", "fn_drop_2", "fn_drop_3"}


def test_23_cross_file_rename_without_updating_callers_caught_by_zl009(tmp_path: Path) -> None:
    pricing = tmp_path / "pricing.py"
    checkout = tmp_path / "checkout.py"
    pricing_before = (
        "def compute_discount(subtotal: float, tier: str) -> float:\n"
        "    if subtotal <= 0:\n"
        "        return 0.0\n"
        "    if tier == 'vip':\n"
        "        return subtotal * 0.20\n"
        "    return subtotal * 0.05\n"
    )
    checkout_src = (
        "from pricing import compute_discount\n"
        "def finalize(subtotal: float, tier: str) -> float:\n"
        "    return subtotal - compute_discount(subtotal, tier)\n"
    )
    pricing.write_text(pricing_before, encoding="utf-8")
    checkout.write_text(checkout_src, encoding="utf-8")

    cfg = Config(root=tmp_path)
    graph = RepoGraphIndex(tmp_path, cfg)
    graph.index_workspace()

    # AI renames compute_discount -> calc_discount in pricing.py ONLY (leaving checkout.py broken!)
    pricing_after = pricing_before.replace("compute_discount", "calc_discount")
    res = check_batch(
        [FileChange(file_path="pricing.py", before_source=pricing_before, after_source=pricing_after, language="python")],
        config=cfg,
        graph=graph,
    )[0]
    assert res.status == "BLOCKED"
    # ZL002 recognizes the structural rename, while ZL009 MUST still block the broken live caller in checkout.py!
    assert not any(v.rule == "ZL002" for v in res.violations)
    assert any(v.rule == "ZL009" and "checkout.py" in v.message for v in res.violations)


def test_24_cross_file_coordinated_rename_with_caller_update_passes_clean(tmp_path: Path) -> None:
    pricing = tmp_path / "pricing.py"
    checkout = tmp_path / "checkout.py"
    pricing_before = (
        "def compute_discount(subtotal: float, tier: str) -> float:\n"
        "    if subtotal <= 0:\n"
        "        return 0.0\n"
        "    if tier == 'vip':\n"
        "        return subtotal * 0.20\n"
        "    return subtotal * 0.05\n"
    )
    checkout_before = (
        "from pricing import compute_discount\n"
        "def finalize(subtotal: float, tier: str) -> float:\n"
        "    return subtotal - compute_discount(subtotal, tier)\n"
    )
    pricing.write_text(pricing_before, encoding="utf-8")
    checkout.write_text(checkout_before, encoding="utf-8")

    cfg = Config(root=tmp_path)
    graph = RepoGraphIndex(tmp_path, cfg)
    graph.index_workspace()

    pricing_after = pricing_before.replace("compute_discount", "calc_discount")
    checkout_after = checkout_before.replace("compute_discount", "calc_discount")
    results = check_batch(
        [
            FileChange(file_path="pricing.py", before_source=pricing_before, after_source=pricing_after, language="python"),
            FileChange(file_path="checkout.py", before_source=checkout_before, after_source=checkout_after, language="python"),
        ],
        config=cfg,
        graph=graph,
    )
    assert all(r.status == "CLEAN" for r in results), [r.violations for r in results]


def test_25_typescript_collateral_auth_block_deletion_caught_by_zl010() -> None:
    before = (
        "export function handleTransfer(req: any, user: any): number {\n"
        "  if (!user || !user.verified) {\n"
        "    auditReject(req.id);\n"
        "    throw new Error('unauthorized');\n"
        "  }\n"
        "  if (req.amount <= 0) {\n"
        "    return 0;\n"
        "  }\n"
        "  let fee = 0;\n"
        "  for (const item of req.items) {\n"
        "    fee += item.price * 0.02;\n"
        "  }\n"
        "  if (fee > 50) {\n"
        "    fee = 50;\n"
        "  }\n"
        "  return req.amount - fee;\n"
        "}\n"
    )
    # AI tweaks fee rate 0.02 -> 0.03 and silently deletes the entire auth check block!
    after = (
        "export function handleTransfer(req: any, user: any): number {\n"
        "  if (req.amount <= 0) {\n"
        "    return 0;\n"
        "  }\n"
        "  let fee = 0;\n"
        "  for (const item of req.items) {\n"
        "    fee += item.price * 0.03;\n"
        "  }\n"
        "  if (fee > 50) {\n"
        "    fee = 50;\n"
        "  }\n"
        "  return req.amount - fee;\n"
        "}\n"
    )
    res = check_source(before, after, language="typescript", file_path="transfer.ts")
    assert any(v.rule == "ZL010" for v in res.violations)


def test_26_unicode_homoglyph_ellipsis_truncation_caught() -> None:
    before = "export function render(x: number): number {\n  return x * 2;\n}\n"
    after = "export function render(x: number): number {\n  // … remaining logic …\n  return x * 2;\n}\n"
    res = check_source(before, after, language="typescript", file_path="view.ts")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL001" for v in res.violations)


def test_27_pretooluse_blocks_breaking_signature_change_before_disk_write(tmp_path: Path) -> None:
    lib = tmp_path / "tax.py"
    api = tmp_path / "api.py"
    lib_before = "def calc_tax(amount: float) -> float:\n    return amount * 0.08\n"
    api_src = "from tax import calc_tax\ndef order_total(a: float) -> float:\n    return a + calc_tax(a)\n"
    lib.write_text(lib_before, encoding="utf-8")
    api.write_text(api_src, encoding="utf-8")

    cfg = Config(root=tmp_path)
    RepoGraphIndex(tmp_path, cfg).index_workspace()

    payload = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Edit",
            "tool_input": {
                "file_path": str(lib),
                "old_string": "def calc_tax(amount: float) -> float:",
                "new_string": "def calc_tax(amount: float, country_code: str) -> float:",
            },
        }
    )
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    rc = run_hook_stdio(
        root=tmp_path,
        config=cfg,
        stdin=io.StringIO(payload),
        stdout=out_buf,
        stderr=err_buf,
    )
    assert rc == PRE_TOOL_BLOCK_EXIT_CODE
    assert "api.py" in err_buf.getvalue()
    # Proof disk was NEVER touched!
    assert lib.read_text(encoding="utf-8") == lib_before


def test_28_syntax_bomb_plus_truncation_combo_fires_zl000_and_zl001_without_fake_zl002() -> None:
    before = (
        "def alpha(x):\n    return x + 1\n\n"
        "def beta(x):\n    return x + 2\n\n"
        "def gamma(x):\n    return x + 3\n"
    )
    after = (
        "def alpha(x:\n"
        "    # ... existing code ...\n"
        "    return x + 1\n\n"
        "def beta(x):\n    return x + 2\n\n"
        "def gamma(x):\n    return x + 3\n"
    )
    res = check_source(before, after, language="python", file_path="combo.py")
    assert res.status == "BLOCKED"
    rules = {v.rule for v in res.violations}
    assert "ZL000" in rules
    assert "ZL001" in rules
    assert "ZL002" not in rules


def test_29_polyglot_clean_edits_zero_false_positives_across_7_languages() -> None:
    cases: list[tuple[str, str, str, str]] = [
        (
            "py",
            "app.py",
            "def add(a: int, b: int) -> int:\n    # TODO: support floats later\n    return a + b\n",
            "def add(a: int, b: int) -> int:\n    # TODO: support floats later\n    # TODO: optimize batching\n    return a + b\n\ndef mul(a: int, b: int) -> int:\n    return a * b\n",
        ),
        (
            "typescript",
            "svc.ts",
            "export function greet(name: string): string {\n  if (!name) return 'hi';\n  return `hi ${name}`;\n}\n",
            "export function greet(name: string): string {\n  if (!name) return 'hi';\n  try {\n    return `hello ${name.trim()}`;\n  } catch (err) {\n    console.error(err);\n    throw err;\n  }\n}\n",
        ),
        (
            "csharp",
            "Score.cs",
            "public class Score { public int Add(int a, int b) { return a + b; } }\n",
            "public class Score { public int Add(int a, int b) { return checked(a + b); } public int Sub(int a, int b) { return a - b; } }\n",
        ),
        (
            "cpp",
            "vec.cpp",
            "int dot2(int ax, int ay, int bx, int by) {\n    return ax * bx + ay * by;\n}\n",
            "int dot2(int ax, int ay, int bx, int by) {\n    return (ax * bx) + (ay * by);\n}\nint lenSq(int x, int y) {\n    return x * x + y * y;\n}\n",
        ),
        (
            "go",
            "calc.go",
            "package calc\nfunc Sum(a int, b int) int {\n\treturn a + b\n}\n",
            "package calc\nfunc Sum(a int, b int) int {\n\treturn a + b\n}\nfunc Diff(a int, b int) int {\n\treturn a - b\n}\n",
        ),
        (
            "rust",
            "lib.rs",
            "pub fn clamp_pos(v: i32) -> i32 {\n    if v < 0 { return 0; }\n    v\n}\n",
            "pub fn clamp_pos(v: i32) -> i32 {\n    if v < 0 { return 0; }\n    v.min(1000)\n}\n",
        ),
        (
            "luau",
            "Damage.luau",
            "local function calc(base: number, mult: number): number\n    if base <= 0 then return 0 end\n    return base * mult\nend\n",
            "local function calc(base: number, mult: number): number\n    if base <= 0 then return 0 end\n    -- TODO: add crit chance\n    return math.floor(base * mult)\nend\n",
        ),
    ]
    for lang, fname, before, after in cases:
        res = check_source(before, after, language=lang, file_path=fname)
        assert res.status == "CLEAN" and res.violations == [], f"False positive on {lang}/{fname}: {res.violations}"


def test_30_rapid_mixed_saves_across_py_cs_luau_and_rbxlx_zero_data_loss(tmp_path: Path) -> None:
    py_f = tmp_path / "srv.py"
    cs_f = tmp_path / "Game.cs"
    luau_f = tmp_path / "Shop.server.luau"
    rbxlx_f = tmp_path / "World.rbxlx"

    py_base = "def f1(x):\n    return x + 1\ndef f2(x):\n    return x + 2\n"
    cs_base = "public class Game { public int A() { return 1; } public int B() { return 2; } }\n"
    luau_base = "local function buy(p, id) if not p then return false end return true end\nlocal function sell(p, id) return true end\n"
    rbxlx_base = _make_rbxlx(include_anticheat=True)

    py_f.write_text(py_base, encoding="utf-8", newline="\n")
    cs_f.write_text(cs_base, encoding="utf-8", newline="\n")
    luau_f.write_text(luau_base, encoding="utf-8", newline="\n")
    rbxlx_f.write_text(rbxlx_base, encoding="utf-8", newline="\n")

    cfg = Config(root=tmp_path, auto_revert=True)
    watcher = SabotageWatcher(tmp_path, cfg, auto_revert=True)
    assert watcher.snapshots.snapshot_workspace() == 4

    # 1. Clean edits on .py and .cs MUST advance snapshots cleanly
    py_v2 = py_base + "def f3(x):\n    return x + 3\n"
    cs_v2 = "public class Game { public int A() { return 10; } public int B() { return 2; } }\n"
    py_f.write_text(py_v2, encoding="utf-8", newline="\n")
    cs_f.write_text(cs_v2, encoding="utf-8", newline="\n")
    r_py = watcher.process_file_change(py_f)
    r_cs = watcher.process_file_change(cs_f)
    assert r_py is not None and r_py[0].status == "CLEAN"
    assert r_cs is not None and r_cs[0].status == "CLEAN"

    # 2. Sabotaged edits on all 4 files MUST revert byte-for-byte to latest clean state
    py_f.write_text("def f1(x):\n    # ... existing code ...\n    return 0\n", encoding="utf-8", newline="\n")
    cs_f.write_text("public class Game { public int A() { return 10; } }\n", encoding="utf-8", newline="\n")
    luau_f.write_text("local function buy(p, id) return true end\n", encoding="utf-8", newline="\n")
    rbxlx_f.write_text(_make_rbxlx(include_anticheat=False), encoding="utf-8", newline="\n")

    for target, expected in ((py_f, py_v2), (cs_f, cs_v2), (luau_f, luau_base), (rbxlx_f, rbxlx_base)):
        out = watcher.process_file_change(target)
        assert out is not None
        assert out[0].status == "BLOCKED", f"Missed sabotage on {target.name}"
        assert out[1] is not None and out[1].is_file()
        assert target.read_text(encoding="utf-8") == expected
