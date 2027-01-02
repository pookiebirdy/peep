# launcher.py — Python 3.11+, ZeroLemma Gate. Uncluttered interactive launcher with folder picker and 1-click AI connect.

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Optional

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text

from zerolemma import __version__
from zerolemma.ai_detect import RadarReport, detect_ai_tools, format_open_tools_summary
from zerolemma.ai_feedback import (
    connect_all_ai_tools,
    connect_selected_ai_tools,
    load_setup_state,
    save_setup_state,
)
from zerolemma.config import CONFIG_FILENAME, ConfigError, load_config, write_default_config
from zerolemma.demo import run_demo
from zerolemma.doctor import render_doctor_report, run_doctor
from zerolemma.engine import check_batch
from zerolemma.game_engines import (
    connect_roblox_studio,
    connect_unity,
    detect_game_engines,
    is_roblox_project_root,
    is_unity_project_root,
)
from zerolemma.git_utils import (
    GitError,
    get_git_root,
    get_head_content,
    get_modified_files,
    install_pre_commit_hook,
)
from zerolemma.parser import detect_language
from zerolemma.reporter import (
    CheckingSpinner,
    format_mascot_text,
    is_mascot_enabled,
    make_console,
    render_check_results,
    render_error,
    render_notice,
    render_radar_report,
)
from zerolemma.rules.base import CheckResult, FileChange
from zerolemma.updater import FetchLatestFunc, RunCmdFunc, run_interactive_update

PromptFunc = Callable[[str], str]
BrowseFunc = Callable[[Path], Optional[Path]]
RadarFunc = Callable[[Path], RadarReport]

CLAUDE_HOOK_SNIPPET = json.dumps(
    {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Edit|Write|MultiEdit",
                    "hooks": [{"type": "command", "command": "zl hook"}],
                }
            ]
        }
    },
    indent=2,
)

CURSOR_HOOK_SNIPPET = json.dumps(
    {
        "version": 1,
        "hooks": {
            "afterFileEdit": [{"command": "zl hook"}],
        },
    },
    indent=2,
)

MCP_CONFIG_SNIPPET = json.dumps(
    {
        "mcpServers": {
            "zerolemma": {
                "command": "zl",
                "args": ["mcp"],
            }
        }
    },
    indent=2,
)


_PROJECT_ROOT_MARKERS: tuple[str, ...] = (
    ".git",
    CONFIG_FILENAME,
    ".zerolemma",
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "CMakeLists.txt",
    "Makefile",
    "Gemfile",
    "composer.json",
)


def is_obvious_project_root(directory: Path) -> bool:
    """Return True when `directory` is already a recognizable project folder (never Home or drive root)."""
    target = Path(directory).resolve()
    if not target.is_dir():
        return False
    try:
        if target == Path.home().resolve() or target == target.parent:
            return False
    except OSError:
        pass
    if any((target / marker).exists() for marker in _PROJECT_ROOT_MARKERS):
        return True
    if is_roblox_project_root(target) or is_unity_project_root(target):
        return True
    return False


def is_interactive_tty() -> bool:
    """Return True only when both stdin and stdout are attached to an interactive terminal."""
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _select_box(console: Console) -> box.Box:
    encoding = (console.encoding or "").lower()
    return box.SQUARE if encoding.startswith("utf") else box.ASCII2


def _default_prompt(message: str) -> str:
    return input(message)


def clean_folder_input(raw: str) -> str:
    """Normalize pasted or drag-and-dropped paths by stripping PowerShell `& ` and quotes."""
    text = raw.strip()
    if text.startswith("& "):
        text = text[2:].strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1].strip()
    return text


def open_folder_dialog(initial_dir: Path) -> Optional[Path]:
    """Open the native OS directory picker using stdlib tkinter, returning None if unavailable or cancelled."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except tk.TclError:
            pass
        selected = filedialog.askdirectory(
            initialdir=str(initial_dir),
            title="Select project folder for ZeroLemma Gate",
            mustexist=True,
        )
        root.destroy()
        if not selected:
            return None
        return Path(selected).resolve()
    except Exception:
        return None


def render_launcher_header(
    console: Console,
    *,
    show_mascot: bool,
) -> None:
    """Render the minimalist obsidian ZeroLemma Gate launcher header with mascot."""
    title = Text()
    if show_mascot:
        title.append_text(format_mascot_text("idle", console=console, compact_header=True))
        title.append("  ", style="bright_black")
    title.append("peep", style="bold white")
    title.append("  |  ", style="bright_black")
    title.append("ZEROLEMMA GATE", style="bold white")
    title.append(f"  v{__version__}", style="bright_black")

    subtitle = Text(
        "1ms local guard that stops AI tools from quietly breaking your code  |  0 cloud, 0 LLM",
        style="bright_black",
    )

    console.print(
        Panel(
            Group(title, subtitle),
            box=_select_box(console),
            border_style="bright_black",
            padding=(0, 1),
        )
    )


def _prompt_project_folder(
    console: Console,
    prompt_fn: PromptFunc,
    initial_dir: Path,
    *,
    browse_fn: BrowseFunc = open_folder_dialog,
) -> Optional[Path]:
    """Prompt for a project directory via Enter (current), typed/pasted path, or 'b' OS folder picker."""
    while True:
        console.print(
            Text.assemble(
                ("Folder to guard ", "bold white"),
                (f"[{initial_dir}]", "bright_black"),
            )
        )
        console.print(
            Text(
                "  Enter = current folder  |  type/paste/drag path  |  b = browse folder picker",
                style="bright_black",
            )
        )
        try:
            raw_in = prompt_fn("> ")
        except (EOFError, KeyboardInterrupt):
            return None

        cleaned = clean_folder_input(raw_in)
        if cleaned.lower() in ("b", "browse"):
            picked = browse_fn(initial_dir)
            if picked is None:
                render_notice(
                    "BROWSE",
                    "Folder picker cancelled or unavailable. Type/paste a path or press Enter.",
                    tag_style="bright_black",
                    console=console,
                )
                continue
            target = picked.resolve()
        else:
            target = initial_dir if not cleaned or cleaned == "." else Path(cleaned).expanduser()
            if not target.is_absolute():
                target = (initial_dir / target).resolve()
            else:
                target = target.resolve()

        if not target.is_dir():
            render_error(f"Directory not found: {target}", console=console)
            continue

        if target == Path.home().resolve():
            console.print(
                Text(
                    "Warning: that is your entire home directory. Pick a specific project folder instead.",
                    style="bold yellow",
                )
            )
            try:
                confirm = prompt_fn("Continue anyway? [y/N]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                return None
            if confirm not in ("y", "yes"):
                continue

        return target


def _format_connected_ai_summary(project_dir: Path) -> str:
    state = load_setup_state(project_dir)
    if not state or state.get("skipped"):
        return ""
    tools = state.get("tools", [])
    if isinstance(tools, list) and tools:
        return ", ".join(str(t) for t in tools[:5])
    return ""


def run_first_time_setup(
    project_dir: Path,
    *,
    console: Console,
    prompt_fn: PromptFunc,
    radar_report: Optional[RadarReport] = None,
) -> bool:
    """Tiny 10-second first-run setup to confirm and connect the user's AI tool(s)."""
    report = radar_report or RadarReport()
    detected_engines = detect_game_engines(project_dir)
    engine_ids = [e.id for e in detected_engines]
    running_ids = [t.id for t in report.running_tools]
    detected_ids = list(dict.fromkeys([*running_ids, *engine_ids])) or [t.id for t in report.tools[:4]]
    detected_labels = [
        f"{t.name} [OPEN]" if t.running else t.name
        for t in (report.running_tools or report.tools[:4])
    ]
    for eng in detected_engines:
        lbl = f"{eng.name} ({', '.join(eng.details[:2])})"
        if not any(eng.name in x for x in detected_labels):
            detected_labels.append(lbl)

    lines: list[Text] = []
    if detected_labels:
        lines.append(
            Text.assemble(
                ("  Detected: ", "bright_black"),
                (", ".join(detected_labels), "bold green"),
            )
        )
    else:
        lines.append(
            Text(
                "  No AI editor detected open right now — pick the one(s) you use below.",
                style="bright_black",
            )
        )

    for eng in detected_engines:
        if eng.id == "roblox-studio":
            if eng.binary_rbxl_only:
                lines.append(
                    Text(
                        "  Roblox note: binary .rbxl cannot be diffed on disk — use Rojo/Argon or save as .rbxlx.",
                        style="yellow",
                    )
                )
            elif eng.workflow_mode == "rbxlx":
                lines.append(
                    Text(
                        "  Roblox note: .rbxlx scripts are guarded on disk (Rojo/Argon recommended for live Studio reload).",
                        style="bright_black",
                    )
                )

    enter_names = list(
        dict.fromkeys(
            [
                *(t.name for t in (report.running_tools or report.tools[:4])),
                *(e.name for e in detected_engines),
            ]
        )
    )
    enter_hint = (
        f"Auto-connect detected ({', '.join(enter_names)})"
        if detected_ids
        else "Auto-connect (Freebuff, Claude Code, Cursor + AGENTS.md)"
    )
    lines.extend(
        [
            Text(""),
            Text("  Which AI / game engine are you coding with in this folder?", style="bold white"),
            Text(""),
            Text.assemble(("  [Enter] ", "bold green"), (enter_hint, "bold white")),
            Text.assemble(("  [1] ", "bold white"), ("Freebuff / Codebuff", "white"), ("              knowledge.md + AGENTS.md", "bright_black")),
            Text.assemble(("  [2] ", "bold white"), ("Claude Code", "white"), ("                      PreToolUse hook + CLAUDE.md", "bright_black")),
            Text.assemble(("  [3] ", "bold white"), ("Cursor", "white"), ("                           hooks + .cursor/rules/peep.mdc", "bright_black")),
            Text.assemble(("  [4] ", "bold white"), ("Codex / Antigravity / OpenClaw", "white"), ("   AGENTS.md + .zerolemma/BLOCKED.md", "bright_black")),
            Text.assemble(("  [5] ", "bold white"), ("Windsurf / VS Code Copilot", "white"), ("       .windsurfrules + copilot-instructions.md", "bright_black")),
            Text.assemble(("  [6] ", "bold cyan"), ("Roblox Studio", "bold white"), ("                    .luau + .rbxlx/.rbxmx live guard", "bright_black")),
            Text.assemble(("  [7] ", "bold cyan"), ("Unity", "bold white"), ("                            Assets/*.cs + shaders, skips Library/", "bright_black")),
            Text.assemble(("  [8] ", "bold white"), ("All of the above", "white")),
            Text.assemble(("  [S] ", "bold white"), ("Skip for now", "bright_black"), ("                     Live Guard still watches locally", "bright_black")),
        ]
    )

    console.print(
        Panel(
            Group(*lines),
            title=Text("First-Time Setup  |  Connect Your AI & Engine", style="bold white"),
            title_align="left",
            box=_select_box(console),
            border_style="bright_black",
            padding=(0, 1),
        )
    )

    try:
        raw = prompt_fn("Pick AI/Engine(s) [Enter, 1-8, 1,6, or S]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False

    if raw in ("s", "skip", "n", "no"):
        save_setup_state(project_dir, tools=[], connected_files=[], skipped=True)
        render_notice(
            "SKIPPED",
            "Live Guard still protects files locally. Connect anytime via [4] Setup.",
            tag_style="bright_black",
            console=console,
        )
        return False

    option_map: dict[str, list[str]] = {
        "1": ["freebuff"],
        "2": ["claude-code"],
        "3": ["cursor"],
        "4": ["codex", "antigravity"],
        "5": ["windsurf", "vscode-copilot"],
        "6": ["roblox-studio"],
        "7": ["unity"],
        "8": ["freebuff", "claude-code", "cursor", "codex", "windsurf", "vscode-copilot", "roblox-studio", "unity"],
    }

    selected_ids: list[str] = []
    if not raw or raw in ("a", "auto"):
        selected_ids = list(detected_ids) if detected_ids else ["freebuff", "claude-code", "cursor"]
    else:
        tokens = [tok.strip() for tok in raw.replace(" ", ",").split(",") if tok.strip()]
        for tok in tokens:
            if tok in option_map:
                selected_ids.extend(option_map[tok])
            else:
                selected_ids.append(tok)

    if not selected_ids:
        selected_ids = ["freebuff", "claude-code", "cursor"]

    try:
        installed = connect_selected_ai_tools(project_dir, selected_ids)
    except OSError as exc:
        render_error(f"Could not write AI config files: {exc}", console=console)
        return False

    for group_paths in installed.values():
        for dest in group_paths:
            render_notice("CONNECTED", str(dest), console=console)

    connected_summary = _format_connected_ai_summary(project_dir) or "your AI"
    render_notice(
        "READY",
        f"Connected to {connected_summary}. Blocked edits now write .zerolemma/BLOCKED.md so your AI fixes them automatically.",
        console=console,
    )
    return True


def _format_project_engine_summary(project_dir: Path) -> str:
    engines = detect_game_engines(project_dir)
    if not engines:
        return ""
    parts: list[str] = []
    for eng in engines:
        if eng.id == "roblox-studio" and eng.binary_rbxl_only:
            parts.append("Roblox Studio [binary .rbxl — use Rojo or .rbxlx]")
        elif eng.details:
            parts.append(f"{eng.name} ({eng.details[0]})")
        else:
            parts.append(eng.name)
    return ", ".join(parts)


def _render_main_menu(
    console: Console,
    project_dir: Path,
    *,
    open_ai_summary: str = "",
    connected_ai_summary: str = "",
) -> None:
    engine_summary = _format_project_engine_summary(project_dir)
    lines: list[Text] = [
        Text.assemble(("Folder: ", "bright_black"), (str(project_dir), "bold white")),
    ]
    if engine_summary:
        style = "bold yellow" if "binary .rbxl" in engine_summary else "bold cyan"
        lines.append(Text.assemble(("Engine: ", "bright_black"), (engine_summary, style)))
    if connected_ai_summary:
        lines.append(Text.assemble(("AI Connected: ", "bright_black"), (connected_ai_summary, "bold green")))
    if open_ai_summary:
        lines.append(Text.assemble(("AI Open: ", "bright_black"), (open_ai_summary, "green")))
    lines.extend(
        [
            Text(""),
            Text.assemble(("  [1] ", "bold green"), ("Live Guard (Watch & Auto-Revert)", "bold white"), ("  - reverts sabotage + tells AI  [Enter]", "bright_black")),
            Text.assemble(("  [2] ", "bold white"), ("Live Monitor (Watch & Alert Only)", "white"), (" - warns without touching files", "bright_black")),
            Text.assemble(("  [3] ", "bold white"), ("Scan Project Now", "white"), ("                  - one-shot check vs Git HEAD", "bright_black")),
            Text.assemble(("  [4] ", "bold white"), ("Setup & Connect AI Tools", "white"), ("          - AI wizard, Roblox, Unity, hooks", "bright_black")),
            Text.assemble(("  [S] ", "bold white"), ("Project Health (Doctor)", "white"), ("           - check hooks, rules & engine status", "bright_black")),
            Text.assemble(("  [D] ", "bold white"), ("Run 1-Second Demo", "white"), ("                 - see a live block in a temp sandbox", "bright_black")),
            Text.assemble(("  [F] ", "bold white"), ("Choose / Change Folder", "white"), ("            - browse OS picker or paste another path", "bright_black")),
            Text.assemble(("  [U] ", "bold white"), ("Update peep", "white"), ("                       - check & auto-update [Y/n]", "bright_black")),
            Text.assemble(("  [5] ", "bold white"), ("Exit", "white")),
        ]
    )
    console.print(
        Panel(
            Group(*lines),
            title=Text("Select Action", style="bold white"),
            title_align="left",
            box=_select_box(console),
            border_style="bright_black",
            padding=(0, 1),
        )
    )


def _run_watch_action(
    project_dir: Path,
    *,
    auto_revert: bool,
    console: Console,
    show_mascot: bool,
    clear_screen: bool = False,
) -> None:
    from zerolemma.cli import run_watch_session

    if clear_screen:
        console.clear()
    try:
        run_watch_session(
            project_dir,
            auto_revert=auto_revert,
            no_mascot=not show_mascot,
            console=console,
        )
        render_notice("STOPPED", "Watch session ended.", tag_style="bright_black", console=console)
    except (ConfigError, OSError, ValueError) as exc:
        render_error(str(exc), console=console)


def _run_scan_action(
    project_dir: Path,
    *,
    console: Console,
    show_mascot: bool,
) -> None:
    try:
        git_root = get_git_root(project_dir)
        if git_root is None:
            render_error(
                f"Not inside a Git repository: {project_dir}. Initialize Git or use Live Guard.",
                console=console,
            )
            return
        cfg = load_config(root=git_root)
        results: list[CheckResult] = []
        with CheckingSpinner(console=console, enabled=show_mascot, label="Scanning Git changes..."):
            git_root_resolved = git_root.resolve()
            changes: list[FileChange] = []
            for rel in get_modified_files(git_root, staged=False):
                rel_path = (
                    rel.resolve().relative_to(git_root_resolved) if rel.is_absolute() else rel
                )
                if cfg.is_ignored(rel_path, git_root):
                    continue
                lang = detect_language(rel_path)
                if lang is None:
                    continue
                before_source = get_head_content(git_root, rel_path) or ""
                abs_target = git_root / rel_path
                if not abs_target.is_file():
                    continue
                raw = abs_target.read_bytes()
                if b"\x00" in raw:
                    continue
                try:
                    after_source = raw.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                changes.append(
                    FileChange(
                        file_path=rel_path.as_posix(),
                        before_source=before_source,
                        after_source=after_source,
                        language=lang,
                    )
                )
            if changes:
                results.extend(check_batch(changes, config=cfg))
        render_check_results(results, console=console, show_mascot=show_mascot)
    except (ConfigError, GitError, OSError, ValueError) as exc:
        render_error(str(exc), console=console)


def _run_setup_submenu(
    project_dir: Path,
    *,
    console: Console,
    prompt_fn: PromptFunc,
    radar_fn: RadarFunc = detect_ai_tools,
) -> None:
    while True:
        lines: list[Text] = [
            Text("  Quick Connect", style="bright_black"),
            Text.assemble(("  [W] ", "bold green"), ("AI Setup Wizard (Pick Your AI)", "bold white"), ("  Freebuff, Claude, Cursor, Roblox, Unity...", "bright_black")),
            Text.assemble(("  [A] ", "bold green"), ("Auto-Connect AI Tools (1-click)", "bold white"), ("  wires open & detected AI tools", "bright_black")),
            Text.assemble(("  [G] ", "bold cyan"), ("Connect Roblox Studio (1-click)", "bold white"), ("  .luau + .rbxlx/.rbxmx + Rojo ignores", "bright_black")),
            Text.assemble(("  [U] ", "bold cyan"), ("Connect Unity (1-click)", "bold white"), ("          Assets/*.cs + shaders, skips Library/", "bright_black")),
            Text(""),
            Text("  Inspect & Config", style="bright_black"),
            Text.assemble(("  [R] ", "bold white"), ("AI Radar (Detect Open Programs)", "white"), ("  Freebuff, Roblox, Unity, Claude, Codex...", "bright_black")),
            Text.assemble(("  [1] ", "bold white"), ("Generate zerolemma.toml", "white"), ("         (peep init)", "bright_black")),
            Text.assemble(("  [2] ", "bold white"), ("Install Git pre-commit hook", "white"), ("     (peep install-hook)", "bright_black")),
            Text.assemble(("  [3] ", "bold white"), ("Show Claude Code hook config", "white"), ("    (.claude/settings.local.json)", "bright_black")),
            Text.assemble(("  [4] ", "bold white"), ("Show Cursor hook config", "white"), ("         (.cursor/hooks.json)", "bright_black")),
            Text.assemble(("  [5] ", "bold white"), ("Show MCP server config", "white"), ("          (peep mcp)", "bright_black")),
            Text.assemble(("  [6] ", "bold white"), ("Back to main menu", "white")),
        ]
        console.print(
            Panel(
                Group(*lines),
                title=Text("Setup & Connect AI Tools", style="bold white"),
                title_align="left",
                box=_select_box(console),
                border_style="bright_black",
                padding=(0, 1),
            )
        )
        try:
            choice = prompt_fn("Choose [W, G, U, A, R, 1-6]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return

        if choice == "w":
            run_first_time_setup(
                project_dir,
                console=console,
                prompt_fn=prompt_fn,
                radar_report=radar_fn(project_dir),
            )
        elif choice in ("g", "roblox"):
            try:
                paths, tip = connect_roblox_studio(project_dir)
                for dest in paths:
                    render_notice("CONNECTED", str(dest), console=console)
                render_notice("ROBLOX", tip, console=console)
            except OSError as exc:
                render_error(str(exc), console=console)
        elif choice in ("u", "unity"):
            try:
                paths, tip = connect_unity(project_dir)
                for dest in paths:
                    render_notice("CONNECTED", str(dest), console=console)
                render_notice("UNITY", tip, console=console)
            except OSError as exc:
                render_error(str(exc), console=console)
        elif choice == "r":
            render_radar_report(radar_fn(project_dir), console=console)
        elif choice == "a":
            try:
                installed = connect_all_ai_tools(project_dir)
                for group_paths in installed.values():
                    for dest in group_paths:
                        render_notice("CONNECTED", str(dest), console=console)
                render_notice(
                    "READY",
                    "AI assistants now get automatic block messages (hooks + .zerolemma/BLOCKED.md).",
                    console=console,
                )
            except OSError as exc:
                render_error(str(exc), console=console)
        elif choice == "1":
            try:
                dest = write_default_config(project_dir, force=False)
                render_notice("INIT", f"Created {dest}", console=console)
            except FileExistsError as exc:
                render_error(f"{exc} Run 'zl init --force' to overwrite.", console=console)
            except OSError as exc:
                render_error(str(exc), console=console)
        elif choice == "2":
            try:
                git_root = get_git_root(project_dir)
                if git_root is None:
                    render_error(f"Not inside a Git repository: {project_dir}", console=console)
                else:
                    hook_path = install_pre_commit_hook(git_root, force=False)
                    render_notice("INSTALLED", f"Git pre-commit hook at {hook_path}", console=console)
            except (GitError, FileExistsError, OSError) as exc:
                render_error(str(exc), console=console)
        elif choice == "3":
            console.print(
                Panel(
                    Text(CLAUDE_HOOK_SNIPPET, style="white"),
                    title=Text("Claude Code (.claude/settings.local.json)", style="bold white"),
                    title_align="left",
                    box=_select_box(console),
                    border_style="bright_black",
                )
            )
        elif choice == "4":
            console.print(
                Panel(
                    Text(CURSOR_HOOK_SNIPPET, style="white"),
                    title=Text("Cursor (.cursor/hooks.json)", style="bold white"),
                    title_align="left",
                    box=_select_box(console),
                    border_style="bright_black",
                )
            )
        elif choice == "5":
            console.print(
                Panel(
                    Text(MCP_CONFIG_SNIPPET, style="white"),
                    title=Text("MCP Client Config (zl mcp)", style="bold white"),
                    title_align="left",
                    box=_select_box(console),
                    border_style="bright_black",
                )
            )
        elif choice in ("6", "b", "back", "q", "exit", ""):
            return
        else:
            render_error(f"Invalid option: {choice!r}. Enter W, G, U, A, R, or 1-6.", console=console)


def run_launcher(
    *,
    console: Optional[Console] = None,
    prompt_fn: Optional[PromptFunc] = None,
    browse_fn: Optional[BrowseFunc] = None,
    radar_fn: Optional[RadarFunc] = None,
    no_mascot: bool = False,
    initial_dir: Optional[Path] = None,
    first_run_setup: Optional[bool] = None,
    prompt_folder: Optional[bool] = None,
    update_fetch_fn: Optional[FetchLatestFunc] = None,
    update_run_fn: Optional[RunCmdFunc] = None,
) -> int:
    """Run the uncluttered interactive ZeroLemma Gate menu and return exit code."""
    live_tty_clear = console is None and prompt_fn is None and is_interactive_tty()
    out = console or make_console()
    ask = prompt_fn or _default_prompt
    picker = browse_fn or open_folder_dialog
    scanner: RadarFunc = radar_fn or (detect_ai_tools if live_tty_clear else (lambda _p: RadarReport()))
    show_mascot = is_mascot_enabled(no_mascot=no_mascot, console=out)
    start_dir = (initial_dir or Path.cwd()).resolve()

    if live_tty_clear:
        out.clear()
    render_launcher_header(out, show_mascot=show_mascot)

    # In live terminal sessions, jump straight into the current folder when already inside a real project;
    # users can switch folders anytime via [F] in the main menu. Still prompt if launched in Home/non-project dir.
    need_folder_prompt = (
        prompt_folder
        if prompt_folder is not None
        else (not is_obvious_project_root(start_dir) if live_tty_clear else True)
    )
    if need_folder_prompt:
        project_dir = _prompt_project_folder(out, ask, start_dir, browse_fn=picker)
        if project_dir is None:
            return 0
    else:
        project_dir = start_dir

    radar_report = scanner(project_dir) if (live_tty_clear or radar_fn is not None) else RadarReport()
    open_ai_summary = format_open_tools_summary(radar_report) if (live_tty_clear or radar_fn is not None) else ""

    should_offer_setup = (
        first_run_setup
        if first_run_setup is not None
        else (live_tty_clear and not bool(load_setup_state(project_dir).get("completed")))
    )
    if should_offer_setup:
        run_first_time_setup(
            project_dir,
            console=out,
            prompt_fn=ask,
            radar_report=radar_report,
        )

    while True:
        connected_ai_summary = _format_connected_ai_summary(project_dir)
        if live_tty_clear:
            out.clear()
            render_launcher_header(out, show_mascot=show_mascot)
        _render_main_menu(
            out,
            project_dir,
            open_ai_summary=open_ai_summary,
            connected_ai_summary=connected_ai_summary,
        )
        try:
            choice = ask("Choose [Enter=1, 1-5, S, D, F, U]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 0

        if choice in ("", "1"):
            _run_watch_action(
                project_dir,
                auto_revert=True,
                console=out,
                show_mascot=show_mascot,
                clear_screen=live_tty_clear,
            )
        elif choice == "2":
            _run_watch_action(
                project_dir,
                auto_revert=False,
                console=out,
                show_mascot=show_mascot,
                clear_screen=live_tty_clear,
            )
        elif choice == "3":
            _run_scan_action(project_dir, console=out, show_mascot=show_mascot)
            if live_tty_clear:
                try:
                    ask("Press Enter to return to menu...")
                except (EOFError, KeyboardInterrupt):
                    return 0
        elif choice == "4":
            if live_tty_clear:
                out.clear()
                render_launcher_header(out, show_mascot=show_mascot)
            _run_setup_submenu(project_dir, console=out, prompt_fn=ask, radar_fn=scanner)
        elif choice in ("s", "status", "doctor"):
            render_doctor_report(run_doctor(project_dir), console=out, no_mascot=not show_mascot)
            if live_tty_clear:
                try:
                    ask("Press Enter to return to menu...")
                except (EOFError, KeyboardInterrupt):
                    return 0
        elif choice in ("d", "demo"):
            is_roblox = any(e.id == "roblox-studio" for e in detect_game_engines(project_dir))
            run_demo(roblox=is_roblox, console=out, no_mascot=not show_mascot)
            if live_tty_clear:
                try:
                    ask("Press Enter to return to menu...")
                except (EOFError, KeyboardInterrupt):
                    return 0
        elif choice in ("f", "folder"):
            picked = _prompt_project_folder(out, ask, project_dir, browse_fn=picker)
            if picked is not None:
                project_dir = picked
                if live_tty_clear or radar_fn is not None:
                    radar_report = scanner(project_dir)
                    open_ai_summary = format_open_tools_summary(radar_report)
                if live_tty_clear and not bool(load_setup_state(project_dir).get("completed")):
                    run_first_time_setup(
                        project_dir,
                        console=out,
                        prompt_fn=ask,
                        radar_report=radar_report,
                    )
        elif choice in ("u", "update"):
            run_interactive_update(
                console=out,
                prompt_fn=ask,
                fetch_latest_fn=update_fetch_fn,
                run_cmd_fn=update_run_fn,
            )
            if live_tty_clear:
                try:
                    ask("Press Enter to return to menu...")
                except (EOFError, KeyboardInterrupt):
                    return 0
        elif choice in ("5", "q", "exit"):
            return 0
        else:
            render_error(f"Invalid option: {choice!r}. Enter 1-5, S, D, F, or U.", console=out)
