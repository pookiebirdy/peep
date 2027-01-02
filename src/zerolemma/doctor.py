# doctor.py — Python 3.11+, peep (ZeroLemma). Project health check, Roblox/Unity readiness, and hook diagnostics.

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text

from zerolemma import __version__
from zerolemma.ai_feedback import blocked_notice_path, load_setup_state
from zerolemma.config import CONFIG_FILENAME, ConfigError, load_config
from zerolemma.fast_fs import fast_has_git_marker, fast_walk_source_files
from zerolemma.game_engines import GameEngineInfo, detect_game_engines
from zerolemma.reporter import format_mascot_text, is_mascot_enabled, make_console

_INTEGRATION_CHECKS: tuple[tuple[str, str], ...] = (
    ("Claude Code hook", ".claude/settings.local.json"),
    ("Cursor hook", ".cursor/hooks.json"),
    ("Cursor rule", ".cursor/rules/peep.mdc"),
    ("AGENTS.md", "AGENTS.md"),
    ("CLAUDE.md", "CLAUDE.md"),
    ("Freebuff/Codebuff", "knowledge.md"),
    ("Windsurf rules", ".windsurfrules"),
    ("Copilot instructions", ".github/copilot-instructions.md"),
    ("Git pre-commit hook", ".git/hooks/pre-commit"),
)


@dataclass(slots=True)
class DoctorReport:
    """Structured health report for a peep-guarded workspace."""

    root: Path
    version: str = __version__
    has_git: bool = False
    has_config: bool = False
    config_error: str = ""
    auto_revert_default: bool = False
    watchable_files: int = 0
    engines: list[GameEngineInfo] = field(default_factory=list)
    connected_tools: list[str] = field(default_factory=list)
    active_integrations: list[tuple[str, str]] = field(default_factory=list)
    has_active_block: bool = False
    warnings: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "version": self.version,
            "has_git": self.has_git,
            "has_config": self.has_config,
            "config_error": self.config_error,
            "auto_revert_default": self.auto_revert_default,
            "watchable_files": self.watchable_files,
            "engines": [
                {
                    "id": e.id,
                    "name": e.name,
                    "workflow_mode": e.workflow_mode,
                    "binary_rbxl_only": e.binary_rbxl_only,
                    "details": list(e.details),
                }
                for e in self.engines
            ],
            "connected_tools": list(self.connected_tools),
            "active_integrations": [
                {"label": lbl, "path": rel} for lbl, rel in self.active_integrations
            ],
            "has_active_block": self.has_active_block,
            "warnings": list(self.warnings),
            "next_steps": list(self.next_steps),
        }


def run_doctor(root: Path) -> DoctorReport:
    """Inspect a project folder and return a clear readiness report for peep."""
    base = Path(root).resolve()
    report = DoctorReport(root=base)
    report.has_git = fast_has_git_marker(base)
    report.has_config = (base / CONFIG_FILENAME).is_file()
    report.engines = detect_game_engines(base)
    report.has_active_block = blocked_notice_path(base).is_file()

    try:
        cfg = load_config(root=base)
        report.auto_revert_default = cfg.auto_revert
    except ConfigError as exc:
        report.config_error = str(exc)
        cfg = None

    if cfg is not None:
        scanned = fast_walk_source_files(base, cfg, max_files=2000)
        report.watchable_files = len(scanned)

    state = load_setup_state(base)
    if isinstance(state.get("tools"), list):
        report.connected_tools = [str(t) for t in state["tools"]]

    for label, rel in _INTEGRATION_CHECKS:
        candidate = base / rel
        if candidate.is_file():
            if rel == ".git/hooks/pre-commit":
                try:
                    txt = candidate.read_text(encoding="utf-8", errors="replace")
                    if "zerolemma" not in txt.lower() and "zl check" not in txt.lower():
                        continue
                except OSError:
                    continue
            report.active_integrations.append((label, rel))

    # Engine-specific honest diagnostics
    for eng in report.engines:
        if eng.id == "roblox-studio":
            if eng.binary_rbxl_only:
                report.warnings.append(
                    "Roblox Studio binary .rbxl detected: peep cannot diff binary .rbxl or in-memory Studio edits. "
                    "Use Rojo/Argon (.luau files) for live auto-revert, or File -> Save to File As -> .rbxlx."
                )
            elif eng.workflow_mode == "rbxlx":
                report.warnings.append(
                    "Roblox .rbxlx XML mode: peep guards and reverts embedded scripts on disk, "
                    "but Roblox Studio requires reopening the .rbxlx file to see external disk reverts "
                    "(use Rojo/Argon for instant live reload inside Studio)."
                )

    if report.config_error:
        report.warnings.append(f"Config error in {CONFIG_FILENAME}: {report.config_error}")
    if report.watchable_files == 0 and not any(e.binary_rbxl_only for e in report.engines):
        report.warnings.append(
            "No supported source files found in this folder yet. Double-check you are inside your project root."
        )
    if report.has_active_block:
        report.warnings.append(
            "Active blocked edit recorded in .zerolemma/BLOCKED.md — fix the violation or run 'peep accept <file>'."
        )

    # Clear, minimal next-step recommendations
    if not report.active_integrations:
        if any(e.id == "roblox-studio" for e in report.engines):
            report.next_steps.append("peep connect --tools roblox   # wire Roblox ignores + AI rules")
        elif any(e.id == "unity" for e in report.engines):
            report.next_steps.append("peep connect --tools unity    # exclude Library/ & .meta + wire AI rules")
        else:
            report.next_steps.append("peep connect                  # wire Claude Code, Cursor & AGENTS.md")
    report.next_steps.append("peep guard                    # start live auto-revert guard (or press Enter in 'peep')")
    if report.has_git:
        report.next_steps.append("peep check                    # one-shot check of modified files vs Git HEAD")

    return report


def _select_box(console: Console) -> box.Box:
    encoding = (console.encoding or "").lower()
    return box.SQUARE if encoding.startswith("utf") else box.ASCII2


def render_doctor_report(
    report: DoctorReport,
    *,
    console: Console | None = None,
    no_mascot: bool = False,
) -> None:
    """Render a crisp, scannable Rich panel for `peep doctor`."""
    out = console or make_console()
    show_mascot = is_mascot_enabled(no_mascot=no_mascot, console=out)

    lines: list[Text] = []
    head = Text()
    if show_mascot:
        head.append_text(format_mascot_text("idle", console=out, compact_header=True))
        head.append("  ", style="bright_black")
    head.append("peep doctor", style="bold white")
    head.append(f"  v{report.version}", style="bright_black")
    lines.append(head)
    lines.append(Text(""))

    lines.append(Text.assemble(("  Folder   : ", "bright_black"), (str(report.root), "bold white")))
    lines.append(
        Text.assemble(
            ("  Files    : ", "bright_black"),
            (f"{report.watchable_files} watchable source file(s)", "white"),
            ("  |  Git: ", "bright_black"),
            ("yes" if report.has_git else "no (Live Guard still works)", "green" if report.has_git else "yellow"),
        )
    )

    if report.engines:
        for eng in report.engines:
            detail_txt = ", ".join(eng.details) if eng.details else eng.workflow_mode
            style = "bold yellow" if eng.binary_rbxl_only else "bold cyan"
            lines.append(
                Text.assemble(
                    ("  Engine   : ", "bright_black"),
                    (f"{eng.name} ", style),
                    (f"({detail_txt})", "white"),
                )
            )

    cfg_label = (
        f"{CONFIG_FILENAME} (auto_revert={'on' if report.auto_revert_default else 'off'})"
        if report.has_config
        else "built-in defaults (11 rules active)"
    )
    lines.append(Text.assemble(("  Config   : ", "bright_black"), (cfg_label, "white")))

    if report.active_integrations:
        labels = ", ".join(lbl for lbl, _rel in report.active_integrations[:6])
        extra = f" +{len(report.active_integrations) - 6} more" if len(report.active_integrations) > 6 else ""
        lines.append(
            Text.assemble(
                ("  AI Hooks : ", "bright_black"),
                (labels + extra, "bold green"),
            )
        )
    else:
        lines.append(
            Text.assemble(
                ("  AI Hooks : ", "bright_black"),
                ("not connected yet (run 'peep connect' or press [4] in 'peep')", "yellow"),
            )
        )

    if report.warnings:
        lines.append(Text(""))
        for warn in report.warnings:
            lines.append(Text.assemble(("  [!] ", "bold yellow"), (warn, "yellow")))

    if report.next_steps:
        lines.append(Text(""))
        lines.append(Text("  Recommended next:", style="bold white"))
        for step in report.next_steps:
            lines.append(Text.assemble(("    $ ", "bright_black"), (step, "white")))

    out.print(
        Panel(
            Group(*lines),
            title=Text("Project Health", style="bold white"),
            title_align="left",
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )
