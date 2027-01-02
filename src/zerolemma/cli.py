# cli.py — Python 3.11+, ZeroLemma Gate. Typer CLI for init, check, watch, accept, undo, install-hook, hook, mcp.

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Optional

import typer

from zerolemma import __version__
from zerolemma.ai_detect import detect_ai_tools
from zerolemma.ai_feedback import (
    build_ai_paste_message,
    connect_all_ai_tools,
    connect_selected_ai_tools,
    copy_to_clipboard,
)
from zerolemma.config import CONFIG_FILENAME, ConfigError, load_config, write_default_config
from zerolemma.demo import run_demo
from zerolemma.doctor import render_doctor_report, run_doctor
from zerolemma.engine import (
    aggregate_status,
    check_batch,
    check_file_against_source,
    check_files,
)
from zerolemma.git_utils import (
    GitError,
    get_git_root,
    get_head_content,
    get_modified_files,
    get_staged_content,
    install_pre_commit_hook,
)
from zerolemma.graph import RepoGraphIndex
from zerolemma.language_catalog import LANGUAGE_CATALOG, search_catalog_languages
from zerolemma.languages import language_parser_tier
from zerolemma.launcher import is_interactive_tty, run_launcher
from zerolemma.mcp_server import run_hook_stdio, run_mcp_server
from zerolemma.parser import detect_language
from zerolemma.reporter import (
    MASCOT_SHOWCASE_CATALOG,
    CheckingSpinner,
    WatchMascotLive,
    format_json_report,
    is_mascot_enabled,
    make_console,
    play_mascot_animation,
    render_check_results,
    render_error,
    render_graph_report,
    render_index_stats,
    render_journal_list,
    render_languages_report,
    render_mascot_menu,
    render_notice,
    render_radar_report,
    render_watch_banner,
    render_watch_event,
    render_watch_override_prompt,
)
from zerolemma.rules.base import CheckResult, FileChange
from zerolemma.snapshots import SnapshotManager
from zerolemma.updater import run_interactive_update
from zerolemma.watcher import SabotageWatcher

EXIT_CLEAN = 0
EXIT_BLOCKED = 1
EXIT_ERROR = 2

app = typer.Typer(
    name="peep",
    help="peep (ZeroLemma Gate) — 1ms local guard that stops AI coding tools from quietly breaking your code.",
    no_args_is_help=False,
    add_completion=False,
)


def _resolve_project_root(hint: Optional[Path] = None) -> Path:
    """Resolve the nearest ancestor containing zerolemma.toml, .git, or .zerolemma (never escaping into Home)."""
    start = (hint or Path.cwd()).resolve()
    if start.is_file():
        start = start.parent
    try:
        home_dir = Path.home().resolve()
    except OSError:
        home_dir = None
    for directory in (start, *start.parents):
        if home_dir is not None and directory == home_dir and start != home_dir:
            break
        if (
            (directory / CONFIG_FILENAME).is_file()
            or (directory / ".git").exists()
            or (directory / ".zerolemma").is_dir()
        ):
            return directory
    return Path.cwd().resolve()


def _display_rel_path(target: Path, root: Path) -> str:
    try:
        return target.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(target)


class _TerminalKeyReader:
    """Cross-platform single-keypress reader using Win32 ReadConsoleInputW (no line-buffering bugs) or POSIX cbreak."""

    def __init__(self, enabled: bool) -> None:
        self._enabled = enabled
        self._win_handle: object = None
        self._win_orig_mode: int | None = None
        self._win_kernel32: object = None
        self._win_input_record_cls: object = None
        self._posix_fd: int | None = None
        self._posix_old: object = None

    def _setup_windows(self) -> None:
        try:
            import ctypes
            from ctypes import wintypes

            class _CHAR_UNION(ctypes.Union):
                _fields_ = [("UnicodeChar", wintypes.WCHAR), ("AsciiChar", wintypes.CHAR)]

            class _KEY_EVENT_RECORD(ctypes.Structure):
                _fields_ = [
                    ("bKeyDown", wintypes.BOOL),
                    ("wRepeatCount", wintypes.WORD),
                    ("wVirtualKeyCode", wintypes.WORD),
                    ("wVirtualScanCode", wintypes.WORD),
                    ("uChar", _CHAR_UNION),
                    ("dwControlKeyState", wintypes.DWORD),
                ]

            class _EVENT_UNION(ctypes.Union):
                _fields_ = [
                    ("KeyEvent", _KEY_EVENT_RECORD),
                    ("_pad", ctypes.c_byte * 16),
                ]

            class _INPUT_RECORD(ctypes.Structure):
                _fields_ = [
                    ("EventType", wintypes.WORD),
                    ("Event", _EVENT_UNION),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
            kernel32.GetStdHandle.restype = wintypes.HANDLE
            kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetConsoleMode.restype = wintypes.BOOL
            kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.SetConsoleMode.restype = wintypes.BOOL
            kernel32.FlushConsoleInputBuffer.argtypes = [wintypes.HANDLE]
            kernel32.FlushConsoleInputBuffer.restype = wintypes.BOOL
            kernel32.GetNumberOfConsoleInputEvents.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetNumberOfConsoleInputEvents.restype = wintypes.BOOL
            kernel32.ReadConsoleInputW.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_INPUT_RECORD),
                wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.ReadConsoleInputW.restype = wintypes.BOOL

            std_input_handle = wintypes.DWORD(-10 & 0xFFFFFFFF)
            handle = kernel32.GetStdHandle(std_input_handle)
            orig_mode = wintypes.DWORD(0)
            if handle and kernel32.GetConsoleMode(handle, ctypes.byref(orig_mode)):
                # Disable line buffering & echo so single keypresses (P, Q, C, A, D, L) arrive immediately.
                enable_processed_input = 0x0001
                enable_line_input = 0x0002
                enable_echo_input = 0x0004
                raw_mode = (orig_mode.value & ~(enable_line_input | enable_echo_input)) | enable_processed_input
                kernel32.SetConsoleMode(handle, raw_mode)
                kernel32.FlushConsoleInputBuffer(handle)
                self._win_handle = handle
                self._win_orig_mode = int(orig_mode.value)
                self._win_kernel32 = kernel32
                self._win_input_record_cls = _INPUT_RECORD
                return
        except Exception:
            pass

        # Fallback: drain msvcrt buffer if running in a non-Win32 PTY
        try:
            import msvcrt

            while msvcrt.kbhit():
                msvcrt.getwch()
        except Exception:
            pass

    def __enter__(self) -> _TerminalKeyReader:
        if not self._enabled:
            return self
        if sys.platform == "win32":
            self._setup_windows()
        else:
            try:
                import termios
                import tty

                fd = sys.stdin.fileno()
                self._posix_old = termios.tcgetattr(fd)
                self._posix_fd = fd
                tty.setcbreak(fd)
                termios.tcflush(fd, termios.TCIFLUSH)
            except Exception:
                self._posix_fd = None
                self._posix_old = None
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._win_handle is not None and self._win_orig_mode is not None and self._win_kernel32 is not None:
            try:
                self._win_kernel32.SetConsoleMode(self._win_handle, self._win_orig_mode)  # type: ignore[attr-defined]
                self._win_kernel32.FlushConsoleInputBuffer(self._win_handle)  # type: ignore[attr-defined]
            except Exception:
                pass
        if self._posix_fd is not None and self._posix_old is not None:
            try:
                import termios

                termios.tcsetattr(self._posix_fd, termios.TCSADRAIN, self._posix_old)
            except Exception:
                pass

    def poll_key(self) -> str | None:
        """Non-blocking read of the next pressed key character, or None."""
        if not self._enabled:
            return None

        if sys.platform == "win32":
            if self._win_handle is not None and self._win_kernel32 is not None and self._win_input_record_cls is not None:
                import ctypes
                from ctypes import wintypes

                count = wintypes.DWORD(0)
                if not self._win_kernel32.GetNumberOfConsoleInputEvents(self._win_handle, ctypes.byref(count)):  # type: ignore[attr-defined]
                    return None
                pending = min(int(count.value), 32)
                for _ in range(pending):
                    rec = self._win_input_record_cls()  # type: ignore[operator]
                    read_cnt = wintypes.DWORD(0)
                    ok = self._win_kernel32.ReadConsoleInputW(  # type: ignore[attr-defined]
                        self._win_handle,
                        ctypes.byref(rec),
                        1,
                        ctypes.byref(read_cnt),
                    )
                    if not ok or read_cnt.value == 0:
                        break
                    # EventType 1 == KEY_EVENT
                    if rec.EventType != 1:
                        continue
                    ke = rec.Event.KeyEvent
                    if not ke.bKeyDown:
                        continue
                    vk = int(ke.wVirtualKeyCode)
                    ch = ke.uChar.UnicodeChar
                    ctrl_down = bool(int(ke.dwControlKeyState) & 0x000C)
                    if ch == "\x03" or (ctrl_down and vk == 0x43):
                        raise KeyboardInterrupt
                    if vk == 0x1B:
                        return "\x1b"
                    if ch and ch != "\x00":
                        return ch
                return None

            # Fallback msvcrt path
            import msvcrt

            if not msvcrt.kbhit():
                return None
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                if msvcrt.kbhit():
                    msvcrt.getwch()
                return None
            if ch == "\x03":
                raise KeyboardInterrupt
            return ch

        import select

        ready, _, _ = select.select([sys.stdin], [], [], 0.0)
        if not ready:
            return None
        ch = sys.stdin.read(1)
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch


def run_watch_session(
    watch_root: Path,
    *,
    auto_revert: Optional[bool] = None,
    debounce_ms: Optional[int] = None,
    config_path: Optional[Path] = None,
    no_mascot: bool = False,
    verbose: bool = False,
    console=None,
    key_poller: Optional[Callable[[], Optional[str]]] = None,
) -> None:
    """Run an interactive or non-interactive watch session with instant [P]/[Q]/[A]/[C]/[D]/[L] controls."""
    cfg = load_config(root=watch_root, config_path=config_path)
    effective_auto_revert = cfg.auto_revert if auto_revert is None else auto_revert
    out = console or make_console()
    show_mascot = is_mascot_enabled(no_mascot=no_mascot, console=out)
    interactive_keys = (key_poller is not None) or is_interactive_tty()
    mascot_live = WatchMascotLive(console=out, enabled=show_mascot)

    blocked_lock = threading.Lock()
    last_blocked: list[tuple[CheckResult, Optional[Path]]] = []
    resuming_flag = threading.Event()

    def _on_scan_start(rel_path: Path) -> None:
        if show_mascot:
            mascot_live.set_state("scanning", rel_path.as_posix())

    def _on_result(result: CheckResult, quarantine_path: Optional[Path]) -> None:
        if result.has_errors:
            with blocked_lock:
                last_blocked[:] = [(result, quarantine_path)]
        if show_mascot:
            mascot_live.emit_event(
                result,
                quarantine_path=quarantine_path,
                verbose=verbose,
                show_override_prompt=interactive_keys and result.has_errors,
            )
        else:
            render_watch_event(
                result,
                quarantine_path=quarantine_path,
                console=out,
                show_mascot=False,
                verbose=verbose,
            )
            if interactive_keys and result.has_errors:
                render_watch_override_prompt(console=out)

    watcher = SabotageWatcher(
        watch_root,
        cfg,
        auto_revert=effective_auto_revert,
        debounce_ms=debounce_ms,
        on_result=_on_result,
        on_scan_start=_on_scan_start,
    )

    with CheckingSpinner(
        console=out,
        enabled=show_mascot,
        label=f"snapshotting {watch_root.name}",
    ):
        watcher.start(background_index=True)

    render_watch_banner(
        watch_root,
        watcher.snapshot_count,
        effective_auto_revert,
        console=out,
        show_mascot=show_mascot,
    )
    if show_mascot:
        mascot_live.start()

    def _resume_async() -> None:
        try:
            count = watcher.resume(resync=True)
            with blocked_lock:
                last_blocked.clear()
            if watcher._stopped.is_set():
                return
            if show_mascot:
                mascot_live.set_has_blocked(False)
                mascot_live.set_state("idle", f"watching {count} files...")
            mascot_live.print_notice(
                "RESUMED",
                f"Re-baselined {count} files. Little guy is watching again.",
            )
        except Exception as exc:
            if not watcher._stopped.is_set():
                watcher._paused.clear()
                if show_mascot:
                    mascot_live.set_state("idle", "watching workspace...")
                mascot_live.print_notice("RESUMED", f"Watching resumed ({exc}).", tag_style="bold yellow")
        finally:
            resuming_flag.clear()

    reader_enabled = interactive_keys and (key_poller is None)
    try:
        with _TerminalKeyReader(enabled=reader_enabled) as key_reader:
            poll = key_poller if key_poller is not None else key_reader.poll_key
            while not watcher._stopped.is_set():
                if interactive_keys:
                    key = poll()
                    if key:
                        cmd = key.lower()

                        if cmd in ("q", "s", "\x1b"):
                            break

                        if cmd == "p":
                            if watcher.paused:
                                if not resuming_flag.is_set():
                                    resuming_flag.set()
                                    if show_mascot:
                                        mascot_live.set_state("scanning", "resuming...")
                                    t = threading.Thread(target=_resume_async, daemon=True)
                                    t.start()
                            else:
                                watcher.pause()
                                if show_mascot:
                                    mascot_live.set_state("paused", "not watching edits")
                                mascot_live.print_notice(
                                    "PAUSED",
                                    "Stopped watching edits. Press [P] to resume or [Q] to stop.",
                                    tag_style="bold yellow",
                                )
                            continue

                        if cmd == "l":
                            mascot_live.clear_and_redraw_banner(
                                watch_root,
                                watcher.snapshot_count,
                                effective_auto_revert,
                            )
                            continue

                        with blocked_lock:
                            current_blocked = last_blocked[0] if last_blocked else None

                        if cmd == "c":
                            if current_blocked is None:
                                mascot_live.print_notice(
                                    "CLEAN",
                                    "No blocked edit to copy right now.",
                                    tag_style="bright_black",
                                )
                            else:
                                b_res, b_qpath = current_blocked
                                msg = build_ai_paste_message(
                                    b_res,
                                    auto_reverted=effective_auto_revert,
                                    quarantine_path=b_qpath,
                                )
                                if copy_to_clipboard(msg):
                                    mascot_live.print_notice(
                                        "COPIED",
                                        f"AI fix message for {b_res.file} copied — paste (Ctrl+V) into your AI chat.",
                                    )
                                else:
                                    mascot_live.print_notice(
                                        "AI MESSAGE",
                                        "Clipboard unavailable — copy below:\n" + msg,
                                        tag_style="bold yellow",
                                    )
                            continue

                        if current_blocked is not None:
                            b_res, b_qpath = current_blocked
                            target_console = mascot_live._live.console if mascot_live._live is not None else out
                            if cmd == "a":
                                restored = watcher.accept_blocked_file(
                                    watch_root / b_res.file,
                                    quarantine_path=b_qpath,
                                )
                                with blocked_lock:
                                    last_blocked.clear()
                                if restored is not None:
                                    mascot_live.print_notice(
                                        "ACCEPTED",
                                        f"{b_res.file} restored & baselined (exact diff recorded).",
                                    )
                                    if show_mascot:
                                        mascot_live.set_has_blocked(False)
                                        mascot_live.set_state("clean", b_res.file)
                            elif cmd == "k":
                                with blocked_lock:
                                    last_blocked.clear()
                                if show_mascot:
                                    mascot_live.set_has_blocked(False)
                                mascot_live.print_notice(
                                    "KEPT BLOCKED",
                                    f"{b_res.file} remains blocked (details in .zerolemma/BLOCKED.md).",
                                    tag_style="bright_black",
                                )
                            elif cmd == "d":
                                render_watch_event(
                                    b_res,
                                    quarantine_path=b_qpath,
                                    console=target_console,
                                    show_mascot=show_mascot,
                                    verbose=True,
                                )
                                render_watch_override_prompt(console=target_console)
                time.sleep(0.03)
    except KeyboardInterrupt:
        pass
    finally:
        # Stop live bar FIRST so terminal responds immediately on [Q]/Ctrl+C, then stop observer quickly.
        mascot_live.stop()
        watcher.stop(timeout=0.5)


def _version_callback(value: bool) -> None:
    if value:
        prog = Path(sys.argv[0]).stem.lower() if sys.argv else "zl"
        if prog == "peep":
            typer.echo(f"peep {__version__} (zerolemma)")
        else:
            typer.echo(f"zl {__version__}")
        raise typer.Exit(code=EXIT_CLEAN)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show ZeroLemma Gate version and exit.",
    ),
    no_mascot: bool = typer.Option(
        False,
        "--no-mascot",
        help="Disable the terminal mascot in interactive mode.",
    ),
) -> None:
    """ZeroLemma Gate deterministic AST sabotage blocker."""
    if ctx.invoked_subcommand is not None:
        return
    if not is_interactive_tty():
        typer.echo(ctx.get_help())
        raise typer.Exit(code=EXIT_CLEAN)
    rc = run_launcher(no_mascot=no_mascot)
    raise typer.Exit(code=rc)


@app.command("demo", rich_help_panel="Quick Start")
def demo_command(
    roblox: bool = typer.Option(
        False,
        "--roblox",
        help="Run the sandbox demo using a Roblox Studio Luau script instead of Python.",
    ),
    no_mascot: bool = typer.Option(
        False,
        "--no-mascot",
        help="Disable the terminal mascot glyphs.",
    ),
) -> None:
    """Run a safe 1-second sandbox demo showing live sabotage detection and atomic auto-revert."""
    rc = run_demo(roblox=roblox, no_mascot=no_mascot)
    raise typer.Exit(code=rc)


@app.command("doctor", rich_help_panel="Quick Start")
def doctor_command(
    path: Optional[Path] = typer.Argument(
        None,
        help="Project folder to inspect (defaults to detected project root).",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit raw JSON health diagnostics.",
    ),
    no_mascot: bool = typer.Option(
        False,
        "--no-mascot",
        help="Disable the terminal mascot glyph.",
    ),
) -> None:
    """Check whether peep is properly set up for this repo, AI tools, Roblox Studio, or Unity."""
    target_dir = (path or _resolve_project_root()).resolve()
    if not target_dir.is_dir():
        render_error(f"Target directory not found: {target_dir}")
        raise typer.Exit(code=EXIT_ERROR)

    report = run_doctor(target_dir)
    if json_output:
        print(json.dumps(report.to_dict(), indent=2))
        raise typer.Exit(code=EXIT_CLEAN)
    render_doctor_report(report, no_mascot=no_mascot)


@app.command("status", rich_help_panel="Quick Start")
def status_command(
    path: Optional[Path] = typer.Argument(
        None,
        help="Project folder to inspect (alias for 'peep doctor').",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit raw JSON health diagnostics.",
    ),
    no_mascot: bool = typer.Option(
        False,
        "--no-mascot",
        help="Disable the terminal mascot glyph.",
    ),
) -> None:
    """Show project readiness, detected game engines, and connected AI hooks (alias for 'peep doctor')."""
    doctor_command(path=path, json_output=json_output, no_mascot=no_mascot)


@app.command("guard", rich_help_panel="Quick Start")
def guard_command(
    path: Optional[Path] = typer.Argument(
        None,
        help="Directory to guard (defaults to detected project root).",
    ),
    debounce_ms: Optional[int] = typer.Option(
        None,
        "--debounce-ms",
        min=0,
        help="Batch debounce window in milliseconds for multi-file save bursts.",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Show all violations instead of the compact top-4 summary.",
    ),
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
    no_mascot: bool = typer.Option(
        False,
        "--no-mascot",
        help="Disable the animated watch mascot and verdict glyphs.",
    ),
) -> None:
    """Start Live Guard immediately with atomic auto-revert enabled (shortcut for 'peep watch --auto-revert')."""
    watch_command(
        path=path,
        auto_revert=True,
        debounce_ms=debounce_ms,
        verbose=verbose,
        config=config,
        no_mascot=no_mascot,
    )


@app.command("update", rich_help_panel="Quick Start")
def update_command(
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Skip the [Y/n] confirmation prompt and update immediately.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        "-f",
        help="Reinstall even if already on the latest PyPI version.",
    ),
) -> None:
    """Check PyPI for a newer version of peep and auto-update after [Y/n] confirmation."""
    result = run_interactive_update(auto_yes=yes, force=force)
    if result.status == "failed":
        raise typer.Exit(code=EXIT_ERROR)
    raise typer.Exit(code=EXIT_CLEAN)


@app.command("init", rich_help_panel="Setup & AI")
def init_command(
    force: bool = typer.Option(
        False,
        "--force",
        "-f",
        help="Overwrite an existing zerolemma.toml.",
    ),
    path: Optional[Path] = typer.Option(
        None,
        "--path",
        help="Target directory for zerolemma.toml (defaults to current directory).",
    ),
) -> None:
    """Initialize a default zerolemma.toml configuration file."""
    target_dir = (path or Path.cwd()).resolve()
    if not target_dir.is_dir():
        render_error(f"Target directory not found: {target_dir}")
        raise typer.Exit(code=EXIT_ERROR)

    try:
        dest = write_default_config(target_dir, force=force)
    except FileExistsError as exc:
        render_error(f"{exc} Use --force to overwrite.")
        raise typer.Exit(code=EXIT_ERROR)
    except OSError as exc:
        render_error(f"Failed to create {CONFIG_FILENAME}: {exc}")
        raise typer.Exit(code=EXIT_ERROR)

    render_notice("INIT", f"Created {dest}")


@app.command("check", rich_help_panel="Quick Start")
def check_command(
    before_file: Optional[Path] = typer.Argument(
        None,
        help="Baseline file (with AFTER_FILE) or single target file to check against baseline.",
    ),
    after_file: Optional[Path] = typer.Argument(
        None,
        help="Modified file to compare against BEFORE_FILE.",
    ),
    staged: bool = typer.Option(
        False,
        "--staged",
        help="Check staged Git index changes against HEAD (Git mode only).",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit raw machine-readable JSON output.",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Show all violations instead of the compact top-4 summary.",
    ),
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
    no_mascot: bool = typer.Option(
        False,
        "--no-mascot",
        help="Disable the terminal mascot glyphs and scanning spinner.",
    ),
) -> None:
    """Run deterministic AST sabotage checks on two files, one file, or Git changes."""
    if staged and before_file is not None:
        render_error("--staged cannot be combined with positional file arguments.")
        raise typer.Exit(code=EXIT_ERROR)

    console = make_console() if not json_output else None
    show_mascot = False if json_output else is_mascot_enabled(no_mascot=no_mascot, console=console)

    results: list[CheckResult] = []
    try:
        with CheckingSpinner(console=console, enabled=show_mascot):
            if before_file is not None and after_file is not None:
                if not before_file.is_file():
                    render_error(f"Baseline file not found: {before_file}")
                    raise typer.Exit(code=EXIT_ERROR)
                if not after_file.is_file():
                    render_error(f"Target file not found: {after_file}")
                    raise typer.Exit(code=EXIT_ERROR)
                root = _resolve_project_root(after_file)
                cfg = load_config(root=root, config_path=config)
                results.append(check_files(before_file, after_file, config=cfg))

            elif before_file is not None:
                target_file = before_file
                if not target_file.is_file():
                    render_error(f"Target file not found: {target_file}")
                    raise typer.Exit(code=EXIT_ERROR)
                root = _resolve_project_root(target_file)
                cfg = load_config(root=root, config_path=config)
                before_source, _source_kind = SnapshotManager(cfg.root, cfg).resolve_before_source(
                    target_file
                )
                if before_source is None:
                    render_error(
                        f"No baseline found for {target_file}. Run 'zl accept {target_file}' or commit it to Git first."
                    )
                    raise typer.Exit(code=EXIT_ERROR)
                display = _display_rel_path(target_file, cfg.root)
                graph = RepoGraphIndex(cfg.root, cfg)
                graph.ensure_indexed()
                results.append(
                    check_file_against_source(
                        before_source,
                        target_file,
                        config=cfg,
                        display_path=display,
                        graph=graph,
                    )
                )

            else:
                git_root = get_git_root(Path.cwd())
                if git_root is None:
                    render_error("Not inside a Git repository.")
                    raise typer.Exit(code=EXIT_ERROR)
                cfg = load_config(root=git_root, config_path=config)
                git_root_resolved = git_root.resolve()
                batch_changes: list[FileChange] = []

                for rel in get_modified_files(git_root, staged=staged):
                    rel_path = (
                        rel.resolve().relative_to(git_root_resolved) if rel.is_absolute() else rel
                    )
                    if cfg.is_ignored(rel_path, git_root):
                        continue
                    lang = detect_language(rel_path)
                    if lang is None:
                        continue
                    before_source = get_head_content(git_root, rel_path) or ""
                    display = rel_path.as_posix()
                    if staged:
                        after_source = get_staged_content(git_root, rel_path)
                        if after_source is None:
                            continue
                    else:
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
                    batch_changes.append(
                        FileChange(
                            file_path=display,
                            before_source=before_source,
                            after_source=after_source,
                            language=lang,
                        )
                    )

                if batch_changes:
                    graph = RepoGraphIndex(git_root, cfg)
                    graph.ensure_indexed()
                    results.extend(check_batch(batch_changes, config=cfg, graph=graph))
    except (ConfigError, GitError, OSError, ValueError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)

    if json_output:
        print(format_json_report(results))
    else:
        render_check_results(results, console=console, show_mascot=show_mascot, verbose=verbose)

    status = aggregate_status(results)
    raise typer.Exit(code=EXIT_BLOCKED if status == "BLOCKED" else EXIT_CLEAN)


@app.command("watch", rich_help_panel="Quick Start")
def watch_command(
    path: Optional[Path] = typer.Argument(
        None,
        help="Directory to watch (defaults to detected project root).",
    ),
    auto_revert: Optional[bool] = typer.Option(
        None,
        "--auto-revert/--no-auto-revert",
        help="Automatically revert blocked edits and quarantine the rejected version.",
    ),
    debounce_ms: Optional[int] = typer.Option(
        None,
        "--debounce-ms",
        min=0,
        help="Batch debounce window in milliseconds for multi-file save bursts.",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Show all violations instead of the compact top-4 summary.",
    ),
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
    no_mascot: bool = typer.Option(
        False,
        "--no-mascot",
        help="Disable the animated watch mascot and verdict glyphs.",
    ),
) -> None:
    """Watch a workspace for live AST sabotage on every file save."""
    if path is not None:
        if not path.is_dir():
            render_error(f"Watch directory not found: {path}")
            raise typer.Exit(code=EXIT_ERROR)
        watch_root = path.resolve()
    else:
        watch_root = _resolve_project_root()

    try:
        run_watch_session(
            watch_root,
            auto_revert=auto_revert,
            debounce_ms=debounce_ms,
            config_path=config,
            no_mascot=no_mascot,
            verbose=verbose,
        )
        render_notice("STOPPED", "Watch session ended.", tag_style="bright_black")
        raise typer.Exit(code=EXIT_CLEAN)
    except (ConfigError, OSError, ValueError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)


@app.command("accept", rich_help_panel="Recovery & Inspection")
def accept_command(
    file: Path = typer.Argument(
        ...,
        help="File whose current contents should become the new baseline snapshot.",
    ),
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
) -> None:
    """Promote the current version of a file to the accepted baseline snapshot."""
    if not file.is_file():
        render_error(f"File not found: {file}")
        raise typer.Exit(code=EXIT_ERROR)

    try:
        root = _resolve_project_root(file)
        cfg = load_config(root=root, config_path=config)
        snapshot_path = SnapshotManager(cfg.root, cfg).accept_file(file)
    except (ConfigError, OSError, ValueError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)

    render_notice("ACCEPTED", f"{file} -> {snapshot_path}")


@app.command("undo", rich_help_panel="Recovery & Inspection")
def undo_command(
    file: Path = typer.Argument(
        ...,
        help="File to restore from the transactional .zerolemma/journal/ ring buffer.",
    ),
    list_entries: bool = typer.Option(
        False,
        "--list",
        "-l",
        help="List available historical snapshots for this file without restoring.",
    ),
    steps: int = typer.Option(
        1,
        "--steps",
        "-n",
        min=1,
        help="How many snapshots back to restore (1 = most recent prior clean snapshot).",
    ),
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
) -> None:
    """Restore or inspect prior clean snapshots from the rolling transactional undo journal."""
    try:
        root = _resolve_project_root(file)
        cfg = load_config(root=root, config_path=config)
        sm = SnapshotManager(cfg.root, cfg)
        display = _display_rel_path(file, cfg.root)

        if list_entries:
            entries = sm.list_journal(file)
            render_journal_list(display, entries)
            raise typer.Exit(code=EXIT_CLEAN)

        restored = sm.undo_file(file, steps=steps)
        if restored is None:
            render_error(f"No undo snapshot at step {steps} for {display}.")
            raise typer.Exit(code=EXIT_ERROR)

        target_path, entry = restored
        render_notice(
            "RESTORED",
            f"{target_path} <- snapshot [{entry.index}] ({entry.timestamp}, sha256:{entry.sha256[:12]})",
        )
    except typer.Exit:
        raise
    except (ConfigError, OSError, ValueError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)


@app.command("install-hook", rich_help_panel="Setup & AI")
def install_hook_command(
    force: bool = typer.Option(
        False,
        "--force",
        "-f",
        help="Overwrite an existing Git pre-commit hook.",
    ),
    path: Optional[Path] = typer.Option(
        None,
        "--path",
        help="Path inside the target Git repository (defaults to current directory).",
    ),
) -> None:
    """Install a Git pre-commit hook that gates commits with 'zl check --staged'."""
    start = (path or Path.cwd()).resolve()
    try:
        git_root = get_git_root(start)
        if git_root is None:
            render_error(f"Not inside a Git repository: {start}")
            raise typer.Exit(code=EXIT_ERROR)
        hook_path = install_pre_commit_hook(git_root, force=force)
    except (GitError, FileExistsError, OSError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)

    render_notice("INSTALLED", f"Git pre-commit hook at {hook_path}")


@app.command("hook", rich_help_panel="Agent Integrations")
def hook_command(
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit structured JSON output on stdout for PreToolUse events instead of stderr text.",
    ),
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
) -> None:
    """Run the stdio PreToolUse / PostToolUse firewall hook for Claude Code and Cursor."""
    try:
        root = _resolve_project_root()
        cfg = load_config(root=root, config_path=config)
        rc = run_hook_stdio(json_output=json_output, root=cfg.root, config=cfg)
    except (ConfigError, OSError, ValueError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)

    raise typer.Exit(code=rc)


@app.command("index", rich_help_panel="Recovery & Inspection")
def index_command(
    path: Optional[Path] = typer.Argument(
        None,
        help="Repository root to index (defaults to detected project root).",
    ),
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
) -> None:
    """Build or incrementally update the local SQLite symbol & call-graph index (.zerolemma/graph.db)."""
    if path is not None:
        if not path.is_dir():
            render_error(f"Directory not found: {path}")
            raise typer.Exit(code=EXIT_ERROR)
        target_root = path.resolve()
    else:
        target_root = _resolve_project_root()

    try:
        cfg = load_config(root=target_root, config_path=config)
        graph = RepoGraphIndex(target_root, cfg)
        stats = graph.index_workspace()
    except (ConfigError, OSError, ValueError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)

    render_index_stats(stats, target_root)


@app.command("graph", rich_help_panel="Recovery & Inspection")
def graph_command(
    symbol: str = typer.Argument(
        ...,
        help="Symbol name (leaf or qualified, e.g. compute_tax or Billing.charge) to inspect.",
    ),
    path: Optional[Path] = typer.Option(
        None,
        "--path",
        help="Repository root (defaults to detected project root).",
    ),
    hops: int = typer.Option(
        2,
        "--hops",
        min=1,
        max=5,
        help="BFS hop depth for impact neighborhood calculation.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit raw JSON graph query output.",
    ),
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
) -> None:
    """Inspect repo-wide callers, callees, and impact neighborhood for any indexed symbol."""
    target_root = (path.resolve() if path is not None else _resolve_project_root())
    if not target_root.is_dir():
        render_error(f"Directory not found: {target_root}")
        raise typer.Exit(code=EXIT_ERROR)

    try:
        cfg = load_config(root=target_root, config_path=config)
        graph = RepoGraphIndex(target_root, cfg)
        graph.ensure_indexed()
        definitions = graph.get_symbol_definitions(symbol)
        callers = graph.get_callers(symbol)
        callees = graph.get_callees(None, symbol)
        neighborhood = graph.get_impact_neighborhood([symbol], max_hops=hops)
    except (ConfigError, OSError, ValueError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)

    if json_output:
        payload = {
            "symbol": symbol,
            "definitions": [
                {
                    "file": d.file_path,
                    "qualified_name": d.qualified_name,
                    "kind": d.kind,
                    "min_args": d.min_args,
                    "max_args": d.max_args,
                    "line": d.start_line,
                }
                for d in definitions
            ],
            "callers": [c.to_dict() for c in callers],
            "callees": [
                {
                    "file": c.caller_file,
                    "caller": c.caller_symbol,
                    "callee": c.callee_name,
                    "line": c.line,
                }
                for c in callees
            ],
            "neighborhood": neighborhood.to_dict(),
        }
        print(json.dumps(payload, indent=2))
        raise typer.Exit(code=EXIT_CLEAN)

    render_graph_report(symbol, definitions, callers, callees, neighborhood)


@app.command("radar", rich_help_panel="Setup & AI")
def radar_command(
    path: Optional[Path] = typer.Argument(
        None,
        help="Project folder to inspect for repo-level AI tool configs alongside open programs.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit raw JSON of all running and installed AI tools.",
    ),
) -> None:
    """Detect all currently open and installed AI coding tools (Claude, ChatGPT, Codex, OpenClaw, Hermes, etc.)."""
    target_dir = (path or _resolve_project_root()).resolve()
    if not target_dir.is_dir():
        render_error(f"Target directory not found: {target_dir}")
        raise typer.Exit(code=EXIT_ERROR)

    report = detect_ai_tools(target_dir)
    if json_output:
        print(json.dumps(report.to_dict(), indent=2))
        raise typer.Exit(code=EXIT_CLEAN)
    render_radar_report(report)


@app.command("languages", rich_help_panel="Recovery & Inspection")
def languages_command(
    query: str = typer.Argument(
        "",
        help="Optional search filter (e.g. luau, c++, shader, sql, rust).",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit all matching languages as JSON.",
    ),
) -> None:
    """List or search all 250 supported programming languages and their parser tier."""
    matches = search_catalog_languages(query)
    if json_output:
        payload = {
            "total_supported": len(LANGUAGE_CATALOG),
            "matched": len(matches),
            "languages": [
                {
                    "id": item.id,
                    "name": item.display_name,
                    "family": item.family,
                    "tier": language_parser_tier(item.id),
                    "extensions": list(item.extensions),
                    "auto_watch": item.auto_watch,
                }
                for item in matches
            ],
        }
        print(json.dumps(payload, indent=2))
        raise typer.Exit(code=EXIT_CLEAN)
    render_languages_report(
        matches,
        total_count=len(LANGUAGE_CATALOG),
        query=query,
        tier_lookup=language_parser_tier,
    )


@app.command("mascot", rich_help_panel="Recovery & Inspection")
def mascot_command(
    animation: Optional[str] = typer.Argument(
        None,
        help="Animation name (coffee_pop, typing, look_around, working, paused, verdicts, all). Omit for picker.",
    ),
    loops: int = typer.Option(
        2,
        "--loops",
        "-n",
        min=1,
        max=20,
        help="How many times to repeat the selected animation.",
    ),
    list_all: bool = typer.Option(
        False,
        "--list",
        "-l",
        help="List all available mascot animations and exit.",
    ),
    open_svg: bool = typer.Option(
        False,
        "--svg",
        help="Open the 60 FPS animated vector SVG mascot (docs/mascot.svg) in your browser.",
    ),
) -> None:
    """Preview and select ZeroLemma mascot animations interactively (or play one directly)."""
    console = make_console()
    valid_names = {item[0] for item in MASCOT_SHOWCASE_CATALOG}

    if open_svg:
        import webbrowser

        pkg_root = Path(__file__).resolve().parent.parent.parent
        svg_path = pkg_root / "docs" / "mascot.svg"
        if not svg_path.is_file():
            render_error(f"Vector SVG not found at {svg_path}")
            raise typer.Exit(code=EXIT_ERROR)
        webbrowser.open(svg_path.as_uri())
        render_notice("SVG", f"Opened animated vector mascot: {svg_path}", console=console)
        raise typer.Exit(code=EXIT_CLEAN)

    if list_all:
        render_mascot_menu(console=console)
        raise typer.Exit(code=EXIT_CLEAN)

    if animation is not None:
        key = animation.strip().lower()
        if key != "all" and key not in valid_names:
            render_error(
                f"Unknown animation: {animation!r}. Available: all, {', '.join(item[0] for item in MASCOT_SHOWCASE_CATALOG)}",
            )
            raise typer.Exit(code=EXIT_ERROR)
        play_mascot_animation(key, console=console, loops=loops)
        raise typer.Exit(code=EXIT_CLEAN)

    if not is_interactive_tty():
        render_mascot_menu(console=console)
        raise typer.Exit(code=EXIT_CLEAN)

    while True:
        console.clear()
        render_mascot_menu(console=console)
        try:
            raw = input(f"Pick animation [0-{len(MASCOT_SHOWCASE_CATALOG)}, name, or Q]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            raise typer.Exit(code=EXIT_CLEAN)

        if raw in ("q", "quit", "exit", ""):
            raise typer.Exit(code=EXIT_CLEAN)

        chosen: Optional[str] = None
        if raw in ("0", "all"):
            chosen = "all"
        elif raw.isdigit():
            idx = int(raw)
            if 1 <= idx <= len(MASCOT_SHOWCASE_CATALOG):
                chosen = MASCOT_SHOWCASE_CATALOG[idx - 1][0]
        elif raw in valid_names:
            chosen = raw

        if chosen is None:
            render_error(f"Invalid choice: {raw!r}. Enter 0-{len(MASCOT_SHOWCASE_CATALOG)} or an animation name.")
            time.sleep(0.9)
            continue

        console.print("")
        play_mascot_animation(chosen, console=console, loops=loops)
        try:
            input("\nPress Enter to pick another (or Ctrl+C to exit)...")
        except (EOFError, KeyboardInterrupt):
            raise typer.Exit(code=EXIT_CLEAN)


@app.command("connect", rich_help_panel="Setup & AI")
def connect_command(
    path: Optional[Path] = typer.Argument(
        None,
        help="Project folder to wire up with your AI tool(s) (Freebuff, Claude Code, Cursor, Codex, etc.).",
    ),
    tools: Optional[str] = typer.Option(
        None,
        "--tools",
        "-t",
        help="Comma-separated AI tools to connect (e.g. 'freebuff', 'freebuff,claude-code', 'cursor').",
    ),
) -> None:
    """Connect your AI coding tool(s) (Freebuff, Claude Code, Cursor, AGENTS.md) so they know when blocked."""
    target_dir = (path or _resolve_project_root()).resolve()
    if not target_dir.is_dir():
        render_error(f"Target directory not found: {target_dir}")
        raise typer.Exit(code=EXIT_ERROR)

    try:
        if tools:
            selected = [tok.strip() for tok in tools.split(",") if tok.strip()]
            installed = connect_selected_ai_tools(target_dir, selected)
        else:
            installed = connect_all_ai_tools(target_dir)
    except OSError as exc:
        render_error(f"Failed to install AI tool hooks: {exc}")
        raise typer.Exit(code=EXIT_ERROR)

    for group_paths in installed.values():
        for dest in group_paths:
            render_notice("CONNECTED", str(dest))


@app.command("mcp", rich_help_panel="Agent Integrations")
def mcp_command(
    config: Optional[Path] = typer.Option(
        None,
        "--config",
        help="Explicit path to zerolemma.toml.",
    ),
) -> None:
    """Start the local ZeroLemma Gate MCP server over stdio."""
    try:
        root = _resolve_project_root()
        cfg = load_config(root=root, config_path=config)
        run_mcp_server(root=cfg.root, config=cfg)
    except KeyboardInterrupt:
        raise typer.Exit(code=EXIT_CLEAN)
    except (ConfigError, OSError, ValueError) as exc:
        render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR)
