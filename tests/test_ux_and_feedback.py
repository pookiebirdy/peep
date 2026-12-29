# test_ux_and_feedback.py — Python 3.11+, ZeroLemma Gate. Tests for pause/resume, folder picker, BLOCKED.md, and zl connect.

from __future__ import annotations

import io
import json
from pathlib import Path

from rich.console import Console
from typer.testing import CliRunner

from zerolemma.ai_feedback import (
    blocked_notice_path,
    build_ai_paste_message,
    connect_all_ai_tools,
)
from zerolemma.cli import EXIT_CLEAN, app
from zerolemma.config import Config
from zerolemma.engine import check_source
from zerolemma.launcher import clean_folder_input, run_launcher
from zerolemma.reporter import WatchMascotLive, get_mascot_glyph
from zerolemma.watcher import SabotageWatcher

FIXTURES_DIR = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parent.parent
RUNNER = CliRunner()


def test_watcher_pause_resume_and_blocked_notice_lifecycle(tmp_path: Path) -> None:
    target = tmp_path / "service.py"
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    target.write_text(baseline, encoding="utf-8", newline="\n")

    cfg = Config(root=tmp_path, auto_revert=True)
    watcher = SabotageWatcher(tmp_path, cfg, auto_revert=True)
    watcher.snapshots.snapshot_workspace()

    # 1. Pause the little guy -> big edits are NOT checked or reverted
    watcher.pause()
    assert watcher.paused is True
    target.write_text(sabotaged, encoding="utf-8", newline="\n")
    assert watcher.process_file_change(target) is None
    assert target.read_text(encoding="utf-8") == sabotaged
    assert not blocked_notice_path(tmp_path).exists()

    # 2. Resume -> re-baselines changes made while paused cleanly
    count = watcher.resume(resync=True)
    assert watcher.paused is False
    assert count == 1
    assert watcher.snapshots.get_snapshot(target) == sabotaged

    # Reset to clean baseline, then sabotage while awake -> MUST revert AND write .zerolemma/BLOCKED.md
    target.write_text(baseline, encoding="utf-8", newline="\n")
    watcher.snapshots.update_snapshot(target, content=baseline)
    target.write_text(sabotaged, encoding="utf-8", newline="\n")
    outcome = watcher.process_file_change(target)
    assert outcome is not None
    res, qpath = outcome
    assert res.status == "BLOCKED"
    assert qpath is not None
    assert target.read_text(encoding="utf-8") == baseline

    notice = blocked_notice_path(tmp_path)
    assert notice.is_file()
    notice_text = notice.read_text(encoding="utf-8")
    assert "ZeroLemma Gate BLOCKED your edit to service.py" in notice_text
    assert "ZL001" in notice_text
    assert "ZL002" in notice_text

    # 3. Accepting blocked edit clears .zerolemma/BLOCKED.md automatically
    restored = watcher.accept_blocked_file(target, quarantine_path=qpath)
    assert restored is not None
    assert not notice.exists()


def test_ai_paste_message_and_watch_mascot_paused_and_quiet_clean() -> None:
    baseline = (FIXTURES_DIR / "python_sabotaged_before.py").read_text(encoding="utf-8")
    sabotaged = (FIXTURES_DIR / "python_sabotaged_after.py").read_text(encoding="utf-8")
    res = check_source(baseline, sabotaged, language="python", file_path="billing.py")

    msg = build_ai_paste_message(res, auto_reverted=True)
    assert "[ZeroLemma Gate BLOCKED your edit to billing.py]" in msg
    assert "automatically reverted" in msg
    assert "ZL001" in msg
    assert "ZL002" in msg
    assert "Action required:" in msg

    # WatchMascotLive: paused state renders sleeping little guy, clean saves produce zero scrollback spam
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=160)
    live = WatchMascotLive(console=console, enabled=True)

    assert "(- -)" in get_mascot_glyph("paused")
    live.set_state("paused", "not watching edits")
    paused_line = live.render_status_line().plain
    assert "(- -)" in paused_line
    assert "PAUSED" in paused_line
    assert "[P] Resume" in paused_line

    clean_res = check_source("def a():\n    return 1\n", "def a():\n    return 2\n", language="python", file_path="a.py")
    live.emit_event(clean_res)
    # Clean save updates the live bar without cluttering scrollback buffer
    assert buf.getvalue() == ""
    assert "[CLEAN]" in live.render_status_line().plain


def test_connect_all_ai_tools_cli_and_idempotency(tmp_path: Path) -> None:
    (tmp_path / "CLAUDE.md").write_text("# Existing Claude Guide\n", encoding="utf-8")
    (tmp_path / ".cursorrules").write_text("Use strict types.\n", encoding="utf-8")

    # Run via `zl connect` CLI twice -> must stay idempotent and preserve existing content
    r1 = RUNNER.invoke(app, ["connect", str(tmp_path)])
    assert r1.exit_code == EXIT_CLEAN
    r2 = RUNNER.invoke(app, ["connect", str(tmp_path)])
    assert r2.exit_code == EXIT_CLEAN

    claude_cfg = json.loads((tmp_path / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
    assert len(claude_cfg["hooks"]["PreToolUse"]) == 1
    assert claude_cfg["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "zl hook"

    cursor_cfg = json.loads((tmp_path / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
    assert len(cursor_cfg["hooks"]["afterFileEdit"]) == 1
    assert cursor_cfg["hooks"]["afterFileEdit"][0]["command"] == "zl hook"

    cursor_mdc = (tmp_path / ".cursor" / "rules" / "peep.mdc").read_text(encoding="utf-8")
    assert "alwaysApply: true" in cursor_mdc
    assert ".zerolemma/BLOCKED.md" in cursor_mdc

    agents_md = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert ".zerolemma/BLOCKED.md" in agents_md
    assert agents_md.count("<!-- zerolemma:start -->") == 1

    claude_md = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    assert "# Existing Claude Guide" in claude_md
    assert claude_md.count("<!-- zerolemma:start -->") == 1

    cursorrules = (tmp_path / ".cursorrules").read_text(encoding="utf-8")
    assert "Use strict types." in cursorrules
    assert cursorrules.count("<!-- zerolemma:start -->") == 1

    # Direct API call also succeeds cleanly
    installed = connect_all_ai_tools(tmp_path)
    assert "claude" in installed and "cursor" in installed and "rules" in installed


def test_launcher_folder_picker_drag_drop_change_folder_and_autoconnect(tmp_path: Path) -> None:
    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()

    # Quote & PowerShell drag-and-drop cleanup
    assert clean_folder_input(f'& "{proj_a}"') == str(proj_a)
    assert clean_folder_input(f"'{proj_b}'") == str(proj_b)

    # Sequence: "b" (browse -> proj_a) -> "f" (change folder) -> quoted proj_b -> "4" (setup) -> "a" (auto-connect) -> "6" (back) -> "5" (exit)
    answers = iter(["b", "f", f'"{proj_b}"', "4", "a", "6", "5"])
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=160)

    rc = run_launcher(
        console=console,
        prompt_fn=lambda _msg: next(answers),
        browse_fn=lambda _initial: proj_a,
        no_mascot=False,
        initial_dir=tmp_path,
    )
    assert rc == 0
    out = buf.getvalue()
    assert proj_a.name in out
    assert proj_b.name in out
    assert (proj_b / ".claude" / "settings.local.json").is_file()
    assert (proj_b / ".cursor" / "hooks.json").is_file()
    assert (proj_b / "AGENTS.md").is_file()


def test_github_page_and_repo_files_exist() -> None:
    assert (REPO_ROOT / "README.md").is_file()
    assert (REPO_ROOT / "docs" / "mascot.svg").is_file()
    assert (REPO_ROOT / ".gitignore").is_file()
    assert (REPO_ROOT / ".github" / "workflows" / "ci.yml").is_file()
    for asset in ("hero.svg", "proof.svg", "relax-coffee.svg", "typing.svg", "blocked.svg", "pause.svg"):
        svg_path = REPO_ROOT / "docs" / "assets" / asset
        assert svg_path.is_file(), f"Missing README SVG asset: {asset}"
        assert "<svg" in svg_path.read_text(encoding="utf-8")
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/assets/hero.svg" in readme
    assert "docs/assets/proof.svg" in readme
    assert "docs/assets/relax-coffee.svg" in readme
    assert "docs/assets/typing.svg" in readme
    assert "docs/assets/blocked.svg" in readme
    assert "docs/assets/pause.svg" in readme


def test_run_watch_session_p_pause_p_resume_and_q_stop_fast(tmp_path: Path) -> None:
    import time

    from zerolemma.cli import run_watch_session

    sample = tmp_path / "app.py"
    sample.write_text("def greet():\n    return 'hi'\n", encoding="utf-8", newline="\n")

    # Event-driven keypresses so slow CI startup never races async resume:
    # 1) press 'p' to pause -> wait for PAUSED
    # 2) press 'p' to resume -> wait for RESUMED
    # 3) press 'q' to stop cleanly
    buf = io.StringIO()
    stage = [0]
    t_watch_loop: list[float] = []
    t_quit_sent: list[float] = []

    def _poller() -> str | None:
        now = time.monotonic()
        if not t_watch_loop:
            t_watch_loop.append(now)
        out = buf.getvalue()
        if stage[0] == 0:
            stage[0] = 1
            return "p"
        if stage[0] == 1 and ("PAUSED" in out or now - t_watch_loop[0] > 3.0):
            stage[0] = 2
            return "p"
        if stage[0] == 2 and ("RESUMED" in out or now - t_watch_loop[0] > 5.0):
            stage[0] = 3
            t_quit_sent.append(now)
            return "q"
        if now - t_watch_loop[0] > 6.0:
            return "q"
        return None

    console = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=100)
    run_watch_session(
        tmp_path,
        auto_revert=True,
        no_mascot=True,
        console=console,
        key_poller=_poller,
    )
    stop_elapsed = (time.monotonic() - t_quit_sent[0]) if t_quit_sent else 0.0
    output = buf.getvalue()
    assert "PAUSED" in output
    assert "RESUMED" in output
    assert stop_elapsed < 3.0, f"Watch stop after [Q] took too long: {stop_elapsed:.2f}s"


def test_zl_mascot_list_and_direct_playback() -> None:
    from zerolemma.reporter import MASCOT_SHOWCASE_CATALOG, play_mascot_animation

    list_res = RUNNER.invoke(app, ["mascot", "--list"])
    assert list_res.exit_code == EXIT_CLEAN
    assert "coffee_pop" in list_res.stdout
    assert "typing" in list_res.stdout
    assert "working" in list_res.stdout
    assert "look_around" in list_res.stdout

    direct_res = RUNNER.invoke(app, ["mascot", "coffee_pop"])
    assert direct_res.exit_code == EXIT_CLEAN
    assert "c[_]" in direct_res.stdout

    typing_res = RUNNER.invoke(app, ["mascot", "typing"])
    assert typing_res.exit_code == EXIT_CLEAN
    assert "typing" in typing_res.stdout

    all_res = RUNNER.invoke(app, ["mascot", "all"])
    assert all_res.exit_code == EXIT_CLEAN
    assert "working" in all_res.stdout

    bad_res = RUNNER.invoke(app, ["mascot", "nonexistent_skit"])
    assert bad_res.exit_code == 2

    # Direct fast preview of every animation in catalog
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=False, no_color=True, width=100)
    for anim_id, _ in MASCOT_SHOWCASE_CATALOG:
        play_mascot_animation(anim_id, console=con, frame_delay_s=0.0)
    assert len(buf.getvalue().splitlines()) >= len(MASCOT_SHOWCASE_CATALOG)


def test_freebuff_detection_and_targeted_connect_cli(tmp_path: Path) -> None:
    from zerolemma.ai_detect import detect_ai_tools
    from zerolemma.ai_feedback import load_setup_state

    # Simulate Freebuff running via process snapshot + node cmdline
    report = detect_ai_tools(
        tmp_path,
        process_snapshot_fn=lambda: ({"freebuff.exe"}, ["node freebuff"]),
        which_fn=lambda name: "/usr/bin/freebuff" if name == "freebuff" else None,
        home_dir=tmp_path / "home",
    )
    ids = {t.id for t in report.running_tools}
    assert "freebuff" in ids

    # Targeted `peep connect --tools freebuff` wires knowledge.md + AGENTS.md without unwanted IDE dotfiles
    res = RUNNER.invoke(app, ["connect", str(tmp_path), "--tools", "freebuff"])
    assert res.exit_code == EXIT_CLEAN
    knowledge_md = (tmp_path / "knowledge.md").read_text(encoding="utf-8")
    assert ".zerolemma/BLOCKED.md" in knowledge_md
    assert "<!-- zerolemma:start -->" in knowledge_md
    assert (tmp_path / "AGENTS.md").is_file()
    assert not (tmp_path / ".cursor" / "hooks.json").exists()

    state = load_setup_state(tmp_path)
    assert state["completed"] is True
    assert "Freebuff" in state["tools"]


def test_first_time_setup_wizard_auto_connects_freebuff_and_persists(tmp_path: Path) -> None:
    from zerolemma.ai_detect import DetectedAITool, RadarReport
    from zerolemma.ai_feedback import load_setup_state

    fake_radar = RadarReport(
        tools=[
            DetectedAITool(
                id="freebuff",
                name="Freebuff",
                kind="cli_agent",
                running=True,
                installed=True,
                configured_in_repo=False,
                integration_mode="knowledge.md + AGENTS.md + .zerolemma/BLOCKED.md",
                evidence=("running",),
                rule_file="knowledge.md",
            )
        ],
        running_process_count=12,
    )

    # Enter (current folder) -> Enter (auto-connect detected Freebuff!) -> "5" (exit)
    answers = iter(["", "", "5"])
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=True, no_color=True, highlight=False, width=160)

    rc = run_launcher(
        console=console,
        prompt_fn=lambda _msg: next(answers),
        radar_fn=lambda _p: fake_radar,
        no_mascot=True,
        initial_dir=tmp_path,
        first_run_setup=True,
    )
    assert rc == 0
    out = buf.getvalue()
    assert "First-Time Setup" in out
    assert "Freebuff [OPEN]" in out
    assert "AI Connected:" in out
    assert "Freebuff" in out
    assert (tmp_path / "knowledge.md").is_file()
    assert (tmp_path / "AGENTS.md").is_file()
    assert load_setup_state(tmp_path)["completed"] is True
