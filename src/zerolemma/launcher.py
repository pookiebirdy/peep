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
from zerolemma.ai_feedback import connect_all_ai_tools
from zerolemma.config import ConfigError, load_config, write_default_config
from zerolemma.engine import check_batch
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
    title.append("ZEROLEMMA GATE", style="bold white")
    title.append(f"  v{__version__}", style="bright_black")

    subtitle = Text(
        "Stops AI tools from silently deleting or truncating your code  |  100% local",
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


def _render_main_menu(
    console: Console,
    project_dir: Path,
    *,
    open_ai_summary: str = "",
) -> None:
    lines: list[Text] = [
        Text.assemble(("Folder: ", "bright_black"), (str(project_dir), "bold white")),
    ]
    if open_ai_summary:
        lines.append(Text.assemble(("AI Open: ", "bright_black"), (open_ai_summary, "green")))
    lines.extend(
        [
            Text(""),
            Text.assemble(("  [1] ", "bold white"), ("Live Guard (Watch & Auto-Revert)", "white"), ("  - reverts sabotage + tells AI", "bright_black")),
            Text.assemble(("  [2] ", "bold white"), ("Live Monitor (Watch & Alert Only)", "white"), (" - warns without touching files", "bright_black")),
            Text.assemble(("  [3] ", "bold white"), ("Scan Project Now", "white"), ("                  - one-shot check vs Git HEAD", "bright_black")),
            Text.assemble(("  [4] ", "bold white"), ("Setup & Connect AI Tools", "white"), ("          - AI radar & 1-click hooks", "bright_black")),
            Text.assemble(("  [F] ", "bold white"), ("Change Folder", "white"), ("                     - pick or paste another folder", "bright_black")),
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
            Text.assemble(("  [A] ", "bold green"), ("Auto-Connect AI Tools (1-click)", "bold white"), ("  wires open & detected AI tools", "bright_black")),
            Text.assemble(("  [R] ", "bold white"), ("AI Radar (Detect Open Programs)", "white"), ("  Claude, ChatGPT, Codex, OpenClaw, Hermes...", "bright_black")),
            Text.assemble(("  [1] ", "bold white"), ("Generate zerolemma.toml", "white"), ("         (zl init)", "bright_black")),
            Text.assemble(("  [2] ", "bold white"), ("Install Git pre-commit hook", "white"), ("     (zl install-hook)", "bright_black")),
            Text.assemble(("  [3] ", "bold white"), ("Show Claude Code hook config", "white"), ("    (.claude/settings.local.json)", "bright_black")),
            Text.assemble(("  [4] ", "bold white"), ("Show Cursor hook config", "white"), ("         (.cursor/hooks.json)", "bright_black")),
            Text.assemble(("  [5] ", "bold white"), ("Show MCP server config", "white"), ("          (zl mcp)", "bright_black")),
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
            choice = prompt_fn("Choose [A, R, 1-6]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return

        if choice == "r":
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
            render_error(f"Invalid option: {choice!r}. Enter A or 1-6.", console=console)


def run_launcher(
    *,
    console: Optional[Console] = None,
    prompt_fn: Optional[PromptFunc] = None,
    browse_fn: Optional[BrowseFunc] = None,
    radar_fn: Optional[RadarFunc] = None,
    no_mascot: bool = False,
    initial_dir: Optional[Path] = None,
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
    project_dir = _prompt_project_folder(out, ask, start_dir, browse_fn=picker)
    if project_dir is None:
        return 0

    open_ai_summary = format_open_tools_summary(scanner(project_dir)) if (live_tty_clear or radar_fn is not None) else ""

    while True:
        if live_tty_clear:
            out.clear()
            render_launcher_header(out, show_mascot=show_mascot)
        _render_main_menu(out, project_dir, open_ai_summary=open_ai_summary)
        try:
            choice = ask("Choose [1-5, F]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 0

        if choice == "1":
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
        elif choice in ("f", "folder"):
            picked = _prompt_project_folder(out, ask, project_dir, browse_fn=picker)
            if picked is not None:
                project_dir = picked
                if live_tty_clear or radar_fn is not None:
                    open_ai_summary = format_open_tools_summary(scanner(project_dir))
        elif choice in ("5", "q", "exit"):
            return 0
        else:
            render_error(f"Invalid option: {choice!r}. Enter 1-5 or F.", console=out)
