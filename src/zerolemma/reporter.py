# reporter.py — Python 3.11+, ZeroLemma Gate. Monochrome Rich terminal rendering, animated mascot, and JSON formatter.

from __future__ import annotations

import json
import math
import os
import random
import sys
import threading
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

from zerolemma.rules.base import BlastRadius, CheckResult, FeatureVector, GateStatus, GateVerdict, Violation

DEFAULT_MAX_VIOLATIONS_PER_FILE = 4

MascotState = Literal["idle", "scanning", "clean", "blocked", "paused"]

MASCOT_FPS: float = 10.0
_MASCOT_FRAME_INTERVAL_S: float = 1.0 / MASCOT_FPS
_CLEAN_HOLD_S: float = 1.5
_BLOCKED_HOLD_S: float = 2.5

# Static iconic header glyph (compact 5-char mark)
MASCOT_HEADER_UNICODE = "(\u2022\u2022)/"
MASCOT_HEADER_ASCII = "(oo)/"


def _build_idle_frames(center: str, left: str, right: str, blink: str, wave: str) -> tuple[str, ...]:
    """Build a 150-frame (15.0s @ 10 FPS) calm loop: normal face, natural blinks, one clear left-right glance every 15s."""
    frames = [center] * 150
    # Quick natural blinks (200ms each)
    for b_start in (26, 82, 134):
        frames[b_start] = blink
        frames[b_start + 1] = blink
    # One unmistakable left -> center -> right -> center look around ~5.0s into each 15s cycle
    for i in range(48, 56):
        frames[i] = left
    frames[56] = center
    frames[57] = center
    for i in range(58, 66):
        frames[i] = right
    # Subtle tiny nod/wave once near ~11.0s
    frames[110] = wave
    frames[111] = wave
    frames[112] = wave
    return tuple(frames)


# Wide 9-char face so left/right eye travel (4 full columns) is unmistakably clear with zero width jitter
MASCOT_IDLE_UNICODE: tuple[str, ...] = _build_idle_frames(
    "(  \u2022\u2022  )/",
    "(\u2022\u2022    )/",
    "(    \u2022\u2022)/",
    "(  --  )/",
    "(  \u2022\u2022  )-",
)
MASCOT_IDLE_ASCII: tuple[str, ...] = _build_idle_frames(
    "(  oo  )/",
    "(oo    )/",
    "(    oo)/",
    "(  --  )/",
    "(  oo  )-",
)

# Calm scanning mascot (normal face with occasional gentle blink — no twitchy eye spam or spinning arm)
MASCOT_SCAN_UNICODE: tuple[str, ...] = tuple(
    "(  --  )/" if i in (28, 29) else "(  \u2022\u2022  )/"
    for i in range(40)
)
MASCOT_SCAN_ASCII: tuple[str, ...] = tuple(
    "(  --  )/" if i in (28, 29) else "(  oo  )/"
    for i in range(40)
)

# 2 special quirky deadpan skits triggered randomly every ~30 seconds in live watch mode:
#   1) coffee_pop — mug POPs right next to him (1 space away) with spark + steam + POPs out (no sipping)
#   2) typing     — tiny illuminated keyboard + keystrokes + [ok] gleam
# Each frame is exact fixed width (14 chars) so `WATCHING` never shifts horizontally.
_QUIRKY_SKIT_DEFS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "coffee_pop": (
        (
            "(  \u2022\u2022  )/     ",
            "(  \u2022\u2022  )/ \u00b7   ",
            "(  \u2022\u2022  )/ \u2726   ",
            "(  \u2022\u2022  )/ c[_]",
            "(    \u2022\u2022)/ c[_]",
            "(    \u2022\u2022)/c[_]~",
            "(  --  )/c[_]~",
            "(    \u2022\u2022)/ c[_]",
            "(  \u2022\u2022  )/ \u2726   ",
            "(  \u2022\u2022  )/ \u00b7   ",
            "(  \u2022\u2022  )/     ",
        ),
        (
            "(  oo  )/     ",
            "(  oo  )/ .   ",
            "(  oo  )/ *   ",
            "(  oo  )/ c[_]",
            "(    oo)/ c[_]",
            "(    oo)/c[_]~",
            "(  --  )/c[_]~",
            "(    oo)/ c[_]",
            "(  oo  )/ *   ",
            "(  oo  )/ .   ",
            "(  oo  )/     ",
        ),
    ),
    "typing": (
        (
            "(  \u2022\u2022  )/     ",
            "(  \u2022\u2022  ) [___]",
            "(  \u2022\u2022  )-[:::]",
            "(  \u2022\u2022  )_[::.]",
            "(  \u2022\u2022  )-[.::]",
            "(    \u2022\u2022)_[:.:]",
            "(  \u2022\u2022  )-[::.]",
            "(\u2022\u2022    )_[.::]",
            "(  --  )-[:::]",
            "(  \u2022\u2022  )/ [ok]",
            "(  \u2022\u2022  )/     ",
        ),
        (
            "(  oo  )/     ",
            "(  oo  ) [___]",
            "(  oo  )-[:::]",
            "(  oo  )_[::.]",
            "(  oo  )-[.::]",
            "(    oo)_[:.:]",
            "(  oo  )-[::.]",
            "(oo    )_[.::]",
            "(  --  )-[:::]",
            "(  oo  )/ [ok]",
            "(  oo  )/     ",
        ),
    ),
}

QUIRKY_SKIT_NAMES: tuple[str, ...] = tuple(_QUIRKY_SKIT_DEFS.keys())
_SKIT_TICKS_PER_FRAME: int = 2  # 200ms per skit frame @ 10 FPS
_SKIT_INTERVAL_MIN_S: float = 25.0
_SKIT_INTERVAL_MAX_S: float = 35.0


def _style_inline_skit_frame(skit_name: str, glyph: str, step: int) -> Text:
    """Apply subtle monochrome greyscale shading to inline watch skit props (sparks, steam, keys)."""
    out = Text()
    face = glyph[:9]
    prop = glyph[9:]
    out.append(face, style="white")
    if skit_name == "coffee_pop":
        for ch in prop:
            if ch in ("\u2726", "*"):
                out.append(ch, style="bold rgb(248,248,248)")
            elif ch == "~":
                out.append(ch, style="rgb(145,145,145)")
            elif ch in ("c", "[", "_", "]"):
                out.append(ch, style="rgb(215,215,215)")
            else:
                out.append(ch, style="rgb(130,130,130)")
    elif skit_name == "typing":
        for idx, ch in enumerate(prop):
            if ch == ".":
                out.append(ch, style="bold rgb(245,245,245)")
            elif ch in ("o", "k"):
                out.append(ch, style="bold rgb(235,235,235)")
            elif ch == ":":
                lvl = 185 if (idx + step) % 2 == 0 else 120
                out.append(ch, style=f"rgb({lvl},{lvl},{lvl})")
            else:
                out.append(ch, style="rgb(145,145,145)")
    else:
        out.append(prop, style="white")
    return out

WORKING_DOT_FRAMES: tuple[str, ...] = (
    "...",
    ".. ",
    ".  ",
    ".. ",
    "...",
    "...",
    ".. ",
    ".  ",
)

MASCOT_CLEAN_UNICODE = "\\(\u2022\u2022)/"
MASCOT_CLEAN_ASCII = "\\(oo)/"
MASCOT_BLOCKED_GLYPH = "(--)|"
MASCOT_PAUSED_FRAMES: tuple[str, ...] = tuple(
    "(- -) zZ" if i < 10 else "(- -) Zz" for i in range(20)
)

_TRUTHY_ENV_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "on"})


def make_console(stderr: bool = False) -> Console:
    """Create a monochrome-safe Rich Console compatible with Windows and POSIX terminals."""
    return Console(stderr=stderr, highlight=False)


def _select_box(console: Console) -> box.Box:
    encoding = (console.encoding or "").lower()
    if encoding.startswith("utf"):
        return box.SQUARE
    return box.ASCII2


def supports_unicode_mascot(console: Console | None = None) -> bool:
    """Return True when the output stream safely supports UTF-8 bullet eyes."""
    stream = getattr(console, "file", None) if console is not None else sys.stdout
    encoding = (
        getattr(stream, "encoding", None)
        or (console.encoding if console is not None else None)
        or getattr(sys.stdout, "encoding", None)
        or ""
    )
    if not encoding:
        return False
    norm = encoding.lower().replace("_", "-")
    if not norm.startswith("utf"):
        return False
    try:
        "\u2022".encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return False
    return True


def is_mascot_enabled(
    *,
    no_mascot: bool = False,
    console: Console | None = None,
) -> bool:
    """Return True only for interactive terminals when mascot is not explicitly disabled."""
    if no_mascot:
        return False
    if os.environ.get("NO_MASCOT", "").strip().lower() in _TRUTHY_ENV_VALUES:
        return False
    target = console if console is not None else make_console()
    return bool(target.is_terminal)


def get_mascot_glyph(
    state: MascotState,
    *,
    frame: int = 0,
    unicode_ok: bool = True,
) -> str:
    """Return the exact deadpan mascot glyph for the given state, frame, and charset."""
    if state == "clean":
        return MASCOT_CLEAN_UNICODE if unicode_ok else MASCOT_CLEAN_ASCII
    if state == "blocked":
        return MASCOT_BLOCKED_GLYPH
    if state == "paused":
        return MASCOT_PAUSED_FRAMES[frame % len(MASCOT_PAUSED_FRAMES)]
    if state == "scanning":
        seq = MASCOT_SCAN_UNICODE if unicode_ok else MASCOT_SCAN_ASCII
        return seq[frame % len(seq)]
    seq = MASCOT_IDLE_UNICODE if unicode_ok else MASCOT_IDLE_ASCII
    return seq[frame % len(seq)]


def _mascot_style(state: MascotState) -> str:
    if state == "clean":
        return "bold green"
    if state == "blocked":
        return "bold red"
    if state == "paused":
        return "yellow"
    if state == "scanning":
        return "bold white"
    return "white"


def format_mascot_text(
    state: MascotState,
    *,
    frame: int = 0,
    console: Console | None = None,
    compact_header: bool = False,
) -> Text:
    """Build a styled Rich Text fragment for the requested mascot state."""
    unicode_ok = supports_unicode_mascot(console)
    if compact_header and state == "idle":
        glyph = MASCOT_HEADER_UNICODE if unicode_ok else MASCOT_HEADER_ASCII
    else:
        glyph = get_mascot_glyph(state, frame=frame, unicode_ok=unicode_ok)
    return Text(glyph, style=_mascot_style(state))


def format_working_glow(frame: int = 0, *, word: str = "working") -> Text:
    """Render a smooth monochrome grey-to-light-grey shimmer across `working...` / `.. ` / `.  `."""
    dots = WORKING_DOT_FRAMES[(frame // 4) % len(WORKING_DOT_FRAMES)]
    full = word + dots
    # Smooth continuous spotlight drifting across the grey text with Gaussian falloff (pure greyscale, zero colors).
    span = len(full) + 8.0
    spot = ((frame * 0.45) % span) - 4.0
    out = Text()
    for idx, ch in enumerate(full):
        dist = idx - spot
        intensity = math.exp(-0.38 * dist * dist)
        level = int(round(98 + intensity * 147))  # 98 (muted grey) -> 245 (soft light grey glow)
        out.append(ch, style=f"rgb({level},{level},{level})")
    return out


def _aggregate_status(results: Sequence[CheckResult]) -> GateStatus:
    return "BLOCKED" if any(result.has_errors for result in results) else "CLEAN"


def _aggregate_verdict(results: Sequence[CheckResult]) -> GateVerdict:
    if any(result.has_errors for result in results):
        return "BLOCKED"
    if any(result.has_warnings for result in results):
        return "WARN"
    return "CLEAN"


def _aggregate_feature_vector(results: Sequence[CheckResult]) -> FeatureVector:
    fv = FeatureVector()
    for result in results:
        if result.skipped:
            continue
        item = result.feature_vector
        if item.line_drop_ratio > fv.line_drop_ratio:
            fv.line_drop_ratio = item.line_drop_ratio
        fv.symbol_loss_count += item.symbol_loss_count
        fv.moves_detected += item.moves_detected
        if item.max_complexity_drop_ratio > fv.max_complexity_drop_ratio:
            fv.max_complexity_drop_ratio = item.max_complexity_drop_ratio
        fv.guard_loss_count += item.guard_loss_count
        fv.syntax_errors += item.syntax_errors
    return fv


def _aggregate_blast_radius(results: Sequence[CheckResult]) -> BlastRadius:
    impacted_files: set[str] = set()
    downstream_callees: set[str] = set()
    broken_callers: list[dict] = []
    edited_blocks: list[dict] = []
    deleted_blocks: list[dict] = []

    for result in results:
        if result.skipped:
            continue
        br = result.blast_radius
        impacted_files.update(br.impacted_files)
        downstream_callees.update(br.downstream_callees)
        broken_callers.extend(br.broken_callers)
        edited_blocks.extend(br.edited_blocks)
        deleted_blocks.extend(br.deleted_blocks)

    return BlastRadius(
        impacted_files=sorted(impacted_files),
        broken_callers=broken_callers,
        downstream_callees=sorted(downstream_callees),
        edited_blocks=edited_blocks,
        deleted_blocks=deleted_blocks,
    )
def _sort_violations_for_display(violations: Sequence[Violation]) -> list[Violation]:
    return sorted(
        violations,
        key=lambda v: (0 if v.severity == "error" else 1, v.line, v.rule, v.symbol),
    )


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return singular if count == 1 else (plural or f"{singular}s")


def _join_clauses(clauses: list[str]) -> str:
    if not clauses:
        return ""
    if len(clauses) == 1:
        return clauses[0]
    if len(clauses) == 2:
        return f"{clauses[0]} and {clauses[1]}"
    return ", ".join(clauses[:-1]) + f", and {clauses[-1]}"


def build_override_hint(file_path: str | None = None) -> str:
    """Return a concise human override instruction for intentional changes."""
    target = file_path if file_path else "<file>"
    return (
        f"Human override (if intentional): run 'zl accept {target}' "
        "or add intentional removals to allow_deleted_symbols in zerolemma.toml."
    )


def build_denial_summary(
    violations: Sequence[Violation],
    *,
    file_path: str | None = None,
) -> str:
    """Build a direct, AI-readable explanation of why an edit was blocked and what to fix."""
    blocking = [v for v in violations if v.severity == "error"]
    if not blocking:
        return "CLEAN: ZeroLemma Gate verified the edit with no blocking sabotage violations."

    clauses: list[str] = []
    actions: list[str] = []

    zl000 = [v for v in blocking if v.rule == "ZL000"]
    if zl000:
        clauses.append(f"introduced {len(zl000)} syntax {_plural(len(zl000), 'error')}")
        actions.append("fix the broken syntax so the file parses cleanly")

    zl001 = [v for v in blocking if v.rule == "ZL001"]
    if zl001:
        clauses.append(f"inserted {len(zl001)} lazy {_plural(len(zl001), 'placeholder')}")
        actions.append("replace placeholder comments with the full real implementation")

    zl002 = [v for v in blocking if v.rule == "ZL002"]
    if zl002:
        names = [v.symbol for v in zl002 if v.symbol]
        if names:
            preview = ", ".join(names[:3])
            if len(names) > 3:
                preview = f"{preview}, +{len(names) - 3} more"
            clauses.append(
                f"deleted {len(zl002)} existing {_plural(len(zl002), 'symbol')} ({preview})"
            )
        else:
            clauses.append(f"deleted {len(zl002)} existing {_plural(len(zl002), 'symbol')}")
        actions.append("restore the missing symbols")

    zl003 = [v for v in blocking if v.rule == "ZL003"]
    if zl003:
        clauses.append(
            f"introduced {len(zl003)} error-swallowing {_plural(len(zl003), 'handler')}"
        )
        actions.append("log, re-raise, or properly handle exceptions instead of swallowing them")

    zl004 = [v for v in blocking if v.rule == "ZL004"]
    if zl004:
        clauses.append(
            f"stripped safety guards from {len(zl004)} {_plural(len(zl004), 'function')}"
        )
        actions.append("restore the removed assertions and guard clauses")

    zl005 = [v for v in blocking if v.rule == "ZL005"]
    if zl005:
        detail = f" ({zl005[0].snippet})" if zl005[0].snippet else ""
        clauses.append(f"triggered mass line deletion{detail}")
        actions.append("restore the deleted lines")

    zl006 = [v for v in blocking if v.rule == "ZL006"]
    if zl006:
        clauses.append(
            f"collapsed logic in {len(zl006)} {_plural(len(zl006), 'function')} into a stub or minimal body"
        )
        actions.append("restore the full control-flow implementation")

    zl007 = [v for v in blocking if v.rule == "ZL007"]
    if zl007:
        clauses.append(f"sabotaged test assertions or added skips ({len(zl007)} finding(s))")
        actions.append("restore the removed test assertions and remove newly added skip markers")

    zl008 = [v for v in blocking if v.rule == "ZL008"]
    if zl008:
        clauses.append(f"stripped decorators/attributes from {len(zl008)} {_plural(len(zl008), 'symbol')}")
        actions.append("restore the removed decorators or attributes")

    zl009 = [v for v in blocking if v.rule == "ZL009"]
    if zl009:
        clauses.append(f"broke live callers in the repo call graph ({len(zl009)} finding(s))")
        actions.append("restore the symbol/signature or update all affected callers in the same edit")

    zl010 = [v for v in blocking if v.rule == "ZL010"]
    if zl010:
        clauses.append(f"silently deleted {len(zl010)} collateral logical {_plural(len(zl010), 'block')}")
        actions.append("restore the deleted control-flow or guard blocks")

    known = {
        "ZL000", "ZL001", "ZL002", "ZL003", "ZL004",
        "ZL005", "ZL006", "ZL007", "ZL008", "ZL009", "ZL010",
    }
    other = [v for v in blocking if v.rule not in known]
    if other:
        clauses.append(f"triggered {len(other)} blocking {_plural(len(other), 'rule')}")
        actions.append("fix all reported violations")

    scope = f" to {file_path}" if file_path else ""
    problem = _join_clauses(clauses)
    fix_step = _join_clauses(actions)
    return (
        f"BLOCKED: Edit{scope} rejected by ZeroLemma Gate. "
        f"You {problem}. "
        f"{fix_step[0].upper() + fix_step[1:]} before retrying."
    )


def _format_violation_lines(violation: Violation) -> list[Text]:
    lines: list[Text] = []

    head = Text()
    if violation.severity == "error":
        head.append("[ERROR] ", style="bold red")
    else:
        head.append("[WARN]  ", style="bold yellow")
    head.append(violation.rule, style="bold white")
    head.append(" ", style="bright_black")
    head.append(violation.name, style="white")
    head.append("  ", style="bright_black")
    head.append(violation.file, style="bold white")
    head.append("  ", style="bright_black")
    head.append(f"line:{violation.line}", style="bright_black")
    if violation.symbol:
        head.append("  ", style="bright_black")
        head.append("symbol:", style="bright_black")
        head.append(violation.symbol, style="white")
    lines.append(head)

    if violation.message:
        msg = Text()
        msg.append("  > ", style="bright_black")
        msg.append(violation.message, style="white")
        lines.append(msg)

    if violation.snippet:
        code = Text()
        code.append("  | ", style="bright_black")
        code.append(violation.snippet, style="dim white")
        lines.append(code)

    if violation.fix_hint:
        hint = Text()
        hint.append("  fix: ", style="bright_black")
        hint.append(violation.fix_hint, style="dim")
        lines.append(hint)

    return lines


def _format_quarantine_line(quarantine_path: Path) -> Text:
    line = Text()
    line.append("REVERTED", style="bold red")
    line.append(" -> quarantine: ", style="bright_black")
    line.append(str(quarantine_path), style="white")
    return line


def _build_violation_panel(
    result: CheckResult,
    console: Console,
    *,
    quarantine_path: Path | None = None,
    verbose: bool = False,
    max_items: int = DEFAULT_MAX_VIOLATIONS_PER_FILE,
) -> Panel:
    ordered = _sort_violations_for_display(result.violations)
    err_count = sum(1 for v in ordered if v.severity == "error")
    warn_count = sum(1 for v in ordered if v.severity == "warn")

    shown = ordered if verbose else ordered[:max_items]
    hidden_count = len(ordered) - len(shown)

    body_items: list[Text] = []
    for idx, violation in enumerate(shown):
        if idx > 0:
            body_items.append(Text(""))
        body_items.extend(_format_violation_lines(violation))

    if hidden_count > 0:
        if body_items:
            body_items.append(Text(""))
        body_items.append(
            Text(
                f"... and {hidden_count} more violation(s). Run with --verbose to expand.",
                style="bright_black",
            )
        )

    if quarantine_path is not None:
        if body_items:
            body_items.append(Text(""))
        body_items.append(_format_quarantine_line(quarantine_path))

    title = Text()
    if result.has_errors:
        title.append("[BLOCKED] ", style="bold red")
    else:
        title.append("[WARN] ", style="bold yellow")
    title.append(result.file, style="bold white")

    subtitle = Text()
    parts: list[str] = []
    if err_count:
        parts.append(f"{err_count} {_plural(err_count, 'error')}")
    if warn_count:
        parts.append(f"{warn_count} {_plural(warn_count, 'warning')}")
    parts.append(f"{result.elapsed_ms:.1f}ms")
    subtitle.append("  |  ".join(parts), style="bright_black")

    border = "red" if result.has_errors else "bright_black"
    return Panel(
        Group(*body_items),
        title=title,
        title_align="left",
        subtitle=subtitle,
        subtitle_align="right",
        box=_select_box(console),
        border_style=border,
        padding=(0, 1),
    )


def format_json_report(results: Sequence[CheckResult]) -> str:
    """Format check results into the canonical JSON gate report with deterministic feature vector."""
    status = _aggregate_status(results)
    verdict = _aggregate_verdict(results)
    violations = [
        violation
        for result in results
        for violation in _sort_violations_for_display(result.violations)
    ]
    blocked_files = [r.file for r in results if r.has_errors]
    first_file = blocked_files[0] if len(blocked_files) == 1 else None
    summary = build_denial_summary(violations, file_path=first_file)
    override_hint = build_override_hint(first_file) if status == "BLOCKED" else ""
    reason = f"{summary} {override_hint}".strip() if status == "BLOCKED" else summary
    fv = _aggregate_feature_vector(results)
    br = _aggregate_blast_radius(results)

    payload = {
        "status": status,
        "verdict": verdict,
        "summary": summary,
        "reason": reason,
        "override_hint": override_hint,
        "feature_vector": fv.to_dict(),
        "blast_radius": br.to_dict(),
        "broken_callers": br.broken_callers,
        "edited_blocks": br.edited_blocks,
        "deleted_blocks": br.deleted_blocks,
        "violations": [violation.to_dict() for violation in violations],
    }
    return json.dumps(payload, indent=2)


def render_check_results(
    results: Sequence[CheckResult],
    *,
    console: Console | None = None,
    show_mascot: bool | None = None,
    verbose: bool = False,
) -> None:
    """Render an obsidian-styled summary and violation blocks for check results."""
    out = console or make_console()
    mascot_on = is_mascot_enabled(console=out) if show_mascot is None else show_mascot

    checked_count = sum(1 for r in results if not r.skipped)
    skipped_count = sum(1 for r in results if r.skipped)
    total_ms = sum(r.elapsed_ms for r in results)
    error_count = sum(1 for r in results for v in r.violations if v.severity == "error")
    warn_count = sum(1 for r in results for v in r.violations if v.severity == "warn")
    status = _aggregate_status(results)
    mascot_state: MascotState = "blocked" if status == "BLOCKED" else "clean"

    header = Text()
    if mascot_on:
        header.append_text(format_mascot_text(mascot_state, console=out))
        header.append("  ", style="bright_black")
    header.append("ZEROLEMMA GATE", style="bold white")
    header.append("  |  ", style="bright_black")
    header.append(f"{checked_count} {_plural(checked_count, 'file')}", style="white")
    if skipped_count:
        header.append(f" ({skipped_count} skipped)", style="bright_black")
    header.append("  |  ", style="bright_black")
    header.append(f"{total_ms:.1f}ms", style="bright_black")
    out.print(
        Panel(
            header,
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )

    for result in results:
        if result.violations:
            out.print(_build_violation_panel(result, out, verbose=verbose))

    footer = Text()
    if status == "BLOCKED":
        if mascot_on:
            footer.append_text(format_mascot_text("blocked", console=out))
            footer.append(" ", style="bold red")
        footer.append("[BLOCKED] ", style="bold red")
        footer.append(f"{error_count} {_plural(error_count, 'error')}", style="bold white")
        if warn_count:
            footer.append(", ", style="bright_black")
            footer.append(f"{warn_count} {_plural(warn_count, 'warning')}", style="yellow")
        footer.append(
            f" across {checked_count} {_plural(checked_count, 'file')} ({total_ms:.1f}ms)",
            style="bright_black",
        )
    else:
        if mascot_on:
            footer.append_text(format_mascot_text("clean", console=out))
            footer.append(" ", style="bold green")
        footer.append("[CLEAN] ", style="bold green")
        footer.append(f"{checked_count} {_plural(checked_count, 'file')} verified", style="white")
        if warn_count:
            footer.append(", ", style="bright_black")
            footer.append(f"{warn_count} {_plural(warn_count, 'warning')}", style="yellow")
        footer.append(f" ({total_ms:.1f}ms)", style="bright_black")
    out.print(footer)

    if status == "BLOCKED":
        all_violations = [v for r in results for v in r.violations]
        blocked_files = [r.file for r in results if r.has_errors]
        first_file = blocked_files[0] if len(blocked_files) == 1 else None

        summary_line = Text()
        summary_line.append("  reason:   ", style="bright_black")
        summary_line.append(
            build_denial_summary(all_violations, file_path=first_file),
            style="white",
        )
        out.print(summary_line)

        override_line = Text()
        override_line.append("  override: ", style="bright_black")
        override_line.append(build_override_hint(first_file), style="dim")
        out.print(override_line)

        br = _aggregate_blast_radius(results)
        if br.impacted_files:
            br_line = Text()
            br_line.append("  blast:    ", style="bright_black")
            br_line.append(
                f"{len(br.impacted_files)} impacted {_plural(len(br.impacted_files), 'file')} "
                f"({', '.join(br.impacted_files[:4])}"
                f"{', ...' if len(br.impacted_files) > 4 else ''})",
                style="dim white",
            )
            out.print(br_line)


def render_watch_banner(
    root: Path,
    snapshot_count: int,
    auto_revert: bool,
    *,
    console: Console | None = None,
    show_mascot: bool | None = None,
) -> None:
    """Render a compact, zero-clutter startup bar for live watch mode."""
    out = console or make_console()
    mascot_on = is_mascot_enabled(console=out) if show_mascot is None else show_mascot

    top = Text()
    if mascot_on:
        top.append_text(format_mascot_text("idle", console=out, compact_header=True))
        top.append("  ", style="bright_black")
    top.append("ZEROLEMMA GATE", style="bold white")
    top.append("  |  ", style="bright_black")
    if auto_revert:
        top.append("AUTO-REVERT", style="bold red")
    else:
        top.append("ALERT ONLY", style="white")
    top.append("  |  ", style="bright_black")
    top.append(f"{snapshot_count} {_plural(snapshot_count, 'file')}", style="white")

    path_line = Text()
    path_line.append("folder: ", style="bright_black")
    path_line.append(str(root), style="white")

    keys_line = Text()
    keys_line.append("keys  : ", style="bright_black")
    keys_line.append("[P]", style="bold white")
    keys_line.append(" Pause/Resume  ", style="bright_black")
    keys_line.append("[C]", style="bold white")
    keys_line.append(" Copy AI msg  ", style="bright_black")
    keys_line.append("[L]", style="bold white")
    keys_line.append(" Clear  ", style="bright_black")
    keys_line.append("[Q]", style="bold white")
    keys_line.append(" Stop", style="bright_black")

    out.print(
        Panel(
            Group(top, path_line, keys_line),
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )


def render_watch_event(
    result: CheckResult,
    *,
    quarantine_path: Path | None = None,
    console: Console | None = None,
    show_mascot: bool | None = None,
    verbose: bool = False,
) -> None:
    """Render a live timestamped event for a watched file modification."""
    out = console or make_console()
    mascot_on = is_mascot_enabled(console=out) if show_mascot is None else show_mascot
    stamp = datetime.now().strftime("%H:%M:%S")

    if result.status == "CLEAN" and not result.violations:
        line = Text()
        line.append(f"[{stamp}] ", style="bright_black")
        if mascot_on:
            line.append_text(format_mascot_text("clean", console=out))
            line.append(" ", style="bold green")
        line.append("[CLEAN] ", style="bold green")
        line.append(result.file, style="white")
        line.append(f" ({result.elapsed_ms:.1f}ms)", style="bright_black")
        out.print(line)
        if quarantine_path is not None:
            out.print(_format_quarantine_line(quarantine_path))
        return

    err_count = sum(1 for v in result.violations if v.severity == "error")
    warn_count = sum(1 for v in result.violations if v.severity == "warn")

    lead = Text()
    lead.append(f"[{stamp}] ", style="bright_black")
    if result.has_errors:
        if mascot_on:
            lead.append_text(format_mascot_text("blocked", console=out))
            lead.append(" ", style="bold red")
        lead.append("[BLOCKED] ", style="bold red")
        lead.append(result.file, style="bold white")
        lead.append(
            f" ({err_count} {_plural(err_count, 'error')}, {result.elapsed_ms:.1f}ms)",
            style="bright_black",
        )
    else:
        if mascot_on:
            lead.append_text(format_mascot_text("clean", console=out))
            lead.append(" ", style="bold green")
        lead.append("[CLEAN] ", style="bold green")
        lead.append(result.file, style="white")
        lead.append(
            f" ({warn_count} {_plural(warn_count, 'warning')}, {result.elapsed_ms:.1f}ms)",
            style="bright_black",
        )
    out.print(lead)
    out.print(
        _build_violation_panel(
            result,
            out,
            quarantine_path=quarantine_path,
            verbose=verbose,
        )
    )


def render_watch_override_prompt(*, console: Console | None = None) -> None:
    """Render the compact one-key action bar for blocked edits in interactive watch mode."""
    out = console or make_console()
    note = Text()
    note.append("  AI notice written to ", style="bright_black")
    note.append(".zerolemma/BLOCKED.md", style="white")
    note.append(" (press [C] to copy fix prompt for your AI chat)", style="bright_black")
    out.print(note)

    line = Text()
    line.append("  [A] ", style="bold white")
    line.append("Accept", style="white")
    line.append("  |  ", style="bright_black")
    line.append("[C] ", style="bold white")
    line.append("Copy AI msg", style="white")
    line.append("  |  ", style="bright_black")
    line.append("[K] ", style="bold white")
    line.append("Keep Blocked", style="white")
    line.append("  |  ", style="bright_black")
    line.append("[D] ", style="bold white")
    line.append("Details", style="white")
    line.append("  |  ", style="bright_black")
    line.append("[P] ", style="bold white")
    line.append("Pause", style="white")
    line.append("  |  ", style="bright_black")
    line.append("[Q] ", style="bold white")
    line.append("Stop", style="white")
    out.print(line)


class CheckingSpinner:
    """Transient 4 FPS scanning spinner using rich.live.Live for interactive `zl check`."""

    def __init__(
        self,
        *,
        console: Console | None = None,
        enabled: bool = True,
        label: str = "Scanning AST...",
    ) -> None:
        self._console = console or make_console()
        self._enabled = enabled and bool(self._console.is_terminal)
        self._label = label
        self._live: Live | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._frame = 0

    def _render_frame(self) -> Text:
        line = Text()
        line.append_text(format_mascot_text("scanning", frame=self._frame, console=self._console))
        line.append("  ", style="bright_black")
        line.append_text(format_working_glow(self._frame))
        if self._label:
            line.append("  ", style="bright_black")
            line.append(self._label, style="bright_black")
        return line

    def _tick_loop(self) -> None:
        while not self._stop_event.wait(_MASCOT_FRAME_INTERVAL_S):
            self._frame += 1
            live = self._live
            if live is not None:
                live.update(self._render_frame(), refresh=True)

    def __enter__(self) -> CheckingSpinner:
        if not self._enabled:
            return self
        self._stop_event.clear()
        self._live = Live(
            self._render_frame(),
            console=self._console,
            auto_refresh=False,
            transient=True,
        )
        self._live.start()
        self._thread = threading.Thread(target=self._tick_loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._live is not None:
            self._live.stop()
            self._live = None


def _build_watch_coffee_pop_frame(
    idx: int,
    *,
    controls: Text,
    unicode_ok: bool,
) -> Group | None:
    """Fixed 3-row zero-vertical-jump coffee POP: slides `controls` smoothly right, pops mug in & out, slides back."""
    center = "(  \u2022\u2022  )/" if unicode_ok else "(  oo  )/"
    look_r = "(    \u2022\u2022)/" if unicode_ok else "(    oo)/"
    blink = "(  --  )/"
    spark = "\u2726" if unicode_ok else "*"
    dot = "\u00b7" if unicode_ok else "."
    bar = "\u2594\u2594\u2594\u2594" if unicode_ok else "----"

    # (gap_width, top_str, top_rgb, face, prop_str, prop_style, bot_str) — smooth ease-out & ease-in horizontal slide!
    beats: tuple[tuple[int, str, int, str, str, str, str], ...] = (
        (0, "", 90, center, "", "white", ""),
        (1, "", 120, center, " ", "white", ""),
        (3, "", 150, center, f" {dot} ", "rgb(185,185,185)", ""),
        (5, f"  {spark}", 248, center, f" {spark}   ", "bold rgb(250,250,250)", ""),
        (6, " POP!", 238, center, " c[_] ", "bold rgb(245,245,245)", f" {bar}"),
        (6, " POP!", 210, look_r, " c[_] ", "rgb(230,230,230)", f" {bar}"),
        (6, "  ~  ", 210, look_r, " c[_] ", "rgb(225,225,225)", f" {bar}"),
        (6, "  ~  ", 195, look_r, " c[_] ", "rgb(225,225,225)", f" {bar}"),
        (6, "   ~ ", 175, look_r, " c[_] ", "rgb(225,225,225)", f" {bar}"),
        (6, "   ~ ", 170, blink, " c[_] ", "rgb(225,225,225)", f" {bar}"),
        (6, "  ~ ~", 150, look_r, " c[_] ", "rgb(220,220,220)", f" {bar}"),
        (6, "  ~  ", 130, look_r, " c[_] ", "rgb(215,215,215)", f" {bar}"),
        (6, "   ~ ", 110, center, " c[_] ", "rgb(210,210,210)", f" {bar}"),
        (6, " POP!", 238, center, f" {spark} {spark}  ", "bold rgb(252,252,252)", ""),
        (5, f"  {spark}", 210, center, f" {spark}   ", "rgb(220,220,220)", ""),
        (3, "", 160, center, f" {dot} ", "rgb(170,170,170)", ""),
        (1, "", 110, center, " ", "white", ""),
        (0, "", 90, center, "", "white", ""),
    )
    # 1 tick (100ms) for smooth slide frames, 2 ticks (200ms) while mug sits steaming
    timeline: list[int] = [0, 1, 2, 3, 4, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 14, 15, 16, 17]
    if idx >= len(timeline):
        return None
    gap, top_s, top_rgb, face, prop, prop_style, bot_s = beats[timeline[idx]]

    r1 = Text()
    if top_s:
        r1.append(" " * 9)
        r1.append(top_s, style=f"rgb({top_rgb},{top_rgb},{top_rgb})")

    r2 = Text()
    r2.append(face, style="white")
    if prop:
        r2.append(prop[:gap].ljust(gap), style=prop_style)
    elif gap > 0:
        r2.append(" " * gap)
    r2.append("  ", style="bright_black")
    r2.append_text(controls)

    r3 = Text()
    if bot_s:
        r3.append(" " * 9)
        r3.append(bot_s, style="rgb(95,95,95)")

    return Group(r1, r2, r3)


def _build_watch_typing_frame(
    idx: int,
    *,
    controls: Text,
    unicode_ok: bool,
) -> Group | None:
    """Fixed 3-row zero-vertical-jump typing skit: slides `controls` smoothly right for mini screen + keyboard."""
    center = "(  \u2022\u2022  )/" if unicode_ok else "(  oo  )/"
    look_r = "(    \u2022\u2022) " if unicode_ok else "(    oo) "
    blink = "(  --  ) "
    cur = "\u258c" if unicode_ok else "_"
    tl, tr, bl, br, hz, vt = (
        ("\u250c", "\u2510", "\u2514", "\u2518", "\u2500", "\u2502")
        if unicode_ok
        else ("+", "+", "+", "+", "-", "|")
    )
    sw = 8

    # Smooth slide in -> type `> zl ok` -> `[ok]` -> smooth slide out
    frames: list[tuple[int, str, str, int]] = [
        (1, center, "", -1),
        (3, center, "", -1),
        (6, center, "", -1),
        (9, center, "", -1),
        (11, look_r, f"> {cur}     ", 0),
        (11, look_r, f"> z{cur}    ", 2),
        (11, look_r, f"> z{cur}    ", 2),
        (11, look_r, f"> zl{cur}   ", 4),
        (11, look_r, f"> zl{cur}   ", 4),
        (11, look_r, f"> zl {cur}  ", 1),
        (11, blink,  f"> zl o{cur} ", 3),
        (11, look_r, f"> zl ok ", 5),
        (11, look_r, f"> zl ok ", 5),
        (11, center, " [CLEAN]", 5),
        (11, center, " [CLEAN]", -1),
        (11, center, " [CLEAN]", -1),
        (9, center, "", -1),
        (6, center, "", -1),
        (3, center, "", -1),
        (1, center, "", -1),
    ]
    if idx >= len(frames):
        return None
    gap, face, scr, lit_key = frames[idx]

    r1 = Text()
    r2 = Text()
    r3 = Text()

    r2.append(face, style="white")
    if scr:
        r1.append(" " * 9)
        r1.append(f" {tl}{hz * sw}{tr}", style="rgb(110,110,110)")

        r2.append(" ")
        r2.append(vt, style="rgb(110,110,110)")
        padded_scr = f"{scr:<{sw}}"[:sw]
        if "CLEAN" in padded_scr:
            r2.append(padded_scr, style="bold rgb(235,235,235)")
        else:
            for ch in padded_scr:
                r2.append(ch, style="bold rgb(248,248,248)" if ch == cur else "rgb(190,190,190)")
        r2.append(vt, style="rgb(110,110,110)")

        # Animated keyboard directly under mascot + monitor bottom edge
        r3.append(" [", style="rgb(120,120,120)")
        for k in range(6):
            r3.append(":", style="bold rgb(250,250,250)" if k == lit_key else "rgb(115,115,115)")
        r3.append("] ", style="rgb(120,120,120)")
        r3.append(f"{bl}{hz * sw}{br}", style="rgb(110,110,110)")
    else:
        r2.append(" " * gap)

    r2.append("  ", style="bright_black")
    r2.append_text(controls)
    return Group(r1, r2, r3)


class WatchMascotLive:
    """Animated ~4 FPS live mascot status line for `zl watch` backed by rich.live.Live."""

    def __init__(
        self,
        *,
        console: Console | None = None,
        enabled: bool = True,
    ) -> None:
        self._console = console or make_console()
        self._enabled = enabled and bool(self._console.is_terminal)
        self._lock = threading.Lock()
        self._state: MascotState = "idle"
        self._detail: str = "watching workspace..."
        self._has_blocked: bool = False
        self._hold_until: float = 0.0
        self._frame: int = 0
        self._active_skit: str | None = None
        self._skit_start_frame: int = 0
        self._last_skit: str | None = None
        self._next_skit_at: float = time.monotonic() + random.uniform(18.0, 26.0)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._live: Live | None = None

    def trigger_random_skit(self, skit_name: str | None = None) -> str:
        """Start a random (or named) special animation (`coffee_pop` or `typing`) immediately."""
        with self._lock:
            if skit_name is not None and skit_name in _QUIRKY_SKIT_DEFS:
                chosen = skit_name
            else:
                pool = [n for n in QUIRKY_SKIT_NAMES if n != self._last_skit] or list(QUIRKY_SKIT_NAMES)
                chosen = random.choice(pool)
            self._active_skit = chosen
            self._skit_start_frame = self._frame
            self._last_skit = chosen
            self._next_skit_at = time.monotonic() + random.uniform(_SKIT_INTERVAL_MIN_S, _SKIT_INTERVAL_MAX_S)
            return chosen

    def set_has_blocked(self, has_blocked: bool) -> None:
        with self._lock:
            self._has_blocked = has_blocked
        live = self._live
        if live is not None:
            live.update(self.render_live_view(), refresh=True)

    def _build_controls_text(self, state: MascotState, detail: str, frame: int, has_blocked: bool) -> Text:
        controls = Text()
        if state == "paused":
            controls.append("PAUSED ", style="bold yellow")
            controls.append(detail, style="bright_black")
            controls.append("  |  [P] Resume  [Q] Stop", style="dim")
        elif state == "clean":
            controls.append("[CLEAN] ", style="bold green")
            controls.append(detail, style="white")
        elif state == "blocked":
            controls.append("[BLOCKED] ", style="bold red")
            controls.append(detail, style="white")
            controls.append("  |  [A] Accept  [C] Copy AI msg  [Q] Stop", style="dim")
        elif state == "scanning":
            controls.append_text(format_working_glow(frame))
            if detail:
                controls.append("  ", style="bright_black")
                controls.append(detail, style="bright_black")
        else:
            controls.append_text(format_working_glow(frame, word="WATCHING"))
            if has_blocked:
                controls.append("  |  [A] Accept  [C] Copy AI msg  [P] Pause  [Q] Stop", style="dim")
            else:
                controls.append("  |  [P] Pause  [L] Clear  [Q] Stop", style="dim")
        return controls

    def _next_view_parts(self) -> tuple[Text, Group]:
        """Compute the status line plus fixed 3-row live view (zero vertical layout shift)."""
        unicode_ok = supports_unicode_mascot(self._console)
        skit_group: Group | None = None
        skit_info: tuple[str, str, int] | None = None

        with self._lock:
            now = time.monotonic()
            if self._state in ("clean", "blocked") and now >= self._hold_until:
                self._state = "idle"
                self._detail = "watching workspace..."
            state = self._state
            detail = self._detail
            frame = self._frame
            has_blocked = self._has_blocked
            controls = self._build_controls_text(state, detail, frame, has_blocked)

            if state == "idle":
                if self._active_skit is None and now >= self._next_skit_at:
                    pool = [n for n in QUIRKY_SKIT_NAMES if n != self._last_skit] or list(QUIRKY_SKIT_NAMES)
                    chosen = random.choice(pool)
                    self._active_skit = chosen
                    self._skit_start_frame = frame
                    self._last_skit = chosen
                    self._next_skit_at = now + random.uniform(_SKIT_INTERVAL_MIN_S, _SKIT_INTERVAL_MAX_S)

                if self._active_skit is not None:
                    idx = frame - self._skit_start_frame
                    skit_group = (
                        _build_watch_coffee_pop_frame(idx, controls=controls, unicode_ok=unicode_ok)
                        if self._active_skit == "coffee_pop"
                        else _build_watch_typing_frame(idx, controls=controls, unicode_ok=unicode_ok)
                    )
                    if skit_group is not None:
                        uni_seq, asc_seq = _QUIRKY_SKIT_DEFS[self._active_skit]
                        seq = uni_seq if unicode_ok else asc_seq
                        step = min(idx // _SKIT_TICKS_PER_FRAME, len(seq) - 1)
                        skit_info = (self._active_skit, seq[step], step)
                    else:
                        self._active_skit = None
            else:
                self._active_skit = None

        line = Text()
        if skit_info is not None:
            line.append_text(_style_inline_skit_frame(*skit_info))
        else:
            raw_glyph = get_mascot_glyph(state, frame=frame, unicode_ok=unicode_ok)
            line.append(raw_glyph, style=_mascot_style(state))
        line.append("  ", style="bright_black")
        line.append_text(controls)

        # Always keep a fixed 3-row stage so `WATCHING...` NEVER jumps down or up during skits!
        live_stage = skit_group if skit_group is not None else Group(Text(""), line, Text(""))
        return line, live_stage

    def render_status_line(self) -> Text:
        """Render the single-line live status bar (callable directly in tests)."""
        line, _stage = self._next_view_parts()
        return line

    def render_live_view(self) -> Group:
        """Render the fixed 3-row watch stage (slides horizontally without vertical jumping)."""
        _line, stage = self._next_view_parts()
        return stage

    def print_notice(self, tag: str, message: str, *, tag_style: str = "bold green") -> None:
        """Thread-safely print a notice line above the live mascot bar."""
        with self._lock:
            target = self._live.console if self._live is not None else self._console
            render_notice(tag, message, tag_style=tag_style, console=target)

    def clear_and_redraw_banner(
        self,
        root: Path,
        snapshot_count: int,
        auto_revert: bool,
    ) -> None:
        """Thread-safely clear the terminal and redraw the compact watch header."""
        with self._lock:
            target = self._live.console if self._live is not None else self._console
            target.clear()
            render_watch_banner(
                root,
                snapshot_count,
                auto_revert,
                console=target,
                show_mascot=self._enabled,
            )

    def set_state(self, state: MascotState, detail: str = "") -> None:
        with self._lock:
            self._state = state
            if detail:
                self._detail = detail
            elif state == "idle":
                self._detail = "watching workspace..."
            elif state == "paused":
                self._detail = "not watching edits"
            if state == "clean":
                self._hold_until = time.monotonic() + _CLEAN_HOLD_S
            elif state == "blocked":
                self._hold_until = time.monotonic() + _BLOCKED_HOLD_S
            else:
                self._hold_until = 0.0

        live = self._live
        if live is not None:
            live.update(self.render_live_view(), refresh=True)

    def emit_event(
        self,
        result: CheckResult,
        *,
        quarantine_path: Path | None = None,
        verbose: bool = False,
        show_override_prompt: bool = False,
    ) -> None:
        """Update the live bar silently on clean saves, and print compact blocks only on alerts."""
        if result.status == "CLEAN" and not result.violations:
            self.set_state("clean", f"{result.file} ({result.elapsed_ms:.1f}ms)")
            return

        target_console = self._live.console if self._live is not None else self._console
        render_watch_event(
            result,
            quarantine_path=quarantine_path,
            console=target_console,
            show_mascot=self._enabled,
            verbose=verbose,
        )
        if show_override_prompt and result.has_errors:
            render_watch_override_prompt(console=target_console)
        if result.has_errors:
            self.set_has_blocked(True)
            self.set_state("blocked", result.file)
        else:
            self.set_state("clean", result.file)

    def _tick_loop(self) -> None:
        while not self._stop_event.wait(_MASCOT_FRAME_INTERVAL_S):
            with self._lock:
                self._frame += 1
            live = self._live
            if live is not None:
                live.update(self.render_live_view(), refresh=True)

    def start(self) -> None:
        if not self._enabled or self._live is not None:
            return
        self._stop_event.clear()
        self._live = Live(
            self.render_live_view(),
            console=self._console,
            auto_refresh=False,
            transient=True,
        )
        self._live.start()
        self._thread = threading.Thread(target=self._tick_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._live is not None:
            self._live.stop()
            self._live = None


def render_error(message: str, *, console: Console | None = None) -> None:
    """Render an error line to stderr in high-contrast red/white."""
    err = console or make_console(stderr=True)
    line = Text()
    line.append("[ERROR] ", style="bold red")
    line.append(message, style="white")
    err.print(line)


def render_notice(
    tag: str,
    message: str,
    *,
    tag_style: str = "bold green",
    console: Console | None = None,
) -> None:
    """Render a compact status confirmation line."""
    out = console or make_console()
    line = Text()
    line.append(f"{tag} ", style=tag_style)
    line.append(message, style="white")
    out.print(line)


def render_journal_list(
    file_display: str,
    entries: Sequence[object],
    *,
    console: Console | None = None,
) -> None:
    """Render the rolling transactional snapshot journal for a file."""
    out = console or make_console()
    if not entries:
        render_notice("JOURNAL", f"No undo snapshots stored for {file_display}.", tag_style="bright_black", console=out)
        return

    lines: list[Text] = []
    for entry in entries:
        idx = getattr(entry, "index", 0)
        ts = getattr(entry, "timestamp", "")
        sha = str(getattr(entry, "sha256", ""))[:12]
        size = getattr(entry, "size_bytes", 0)
        row = Text()
        row.append(f"  [{idx}] ", style="bold white")
        row.append(f"{ts}  ", style="white")
        row.append(f"sha256:{sha}  ", style="bright_black")
        row.append(f"{size} bytes", style="bright_black")
        lines.append(row)

    out.print(
        Panel(
            Group(*lines),
            title=Text(f"Undo Journal: {file_display}", style="bold white"),
            title_align="left",
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )


def render_index_stats(
    stats: object,
    root: Path,
    *,
    console: Console | None = None,
) -> None:
    """Render summary output after `zl index` completes."""
    out = console or make_console()
    reindexed = getattr(stats, "files_reindexed", 0)
    skipped = getattr(stats, "files_skipped", 0)
    removed = getattr(stats, "files_removed", 0)
    total_files = getattr(stats, "total_files", 0)
    total_symbols = getattr(stats, "total_symbols", 0)
    total_edges = getattr(stats, "total_edges", 0)
    elapsed_ms = getattr(stats, "elapsed_ms", 0.0)

    lines: list[Text] = [
        Text.assemble(("root      : ", "bright_black"), (str(root), "white")),
        Text.assemble(
            ("indexed   : ", "bright_black"),
            (f"{total_files} files  |  {total_symbols} symbols  |  {total_edges} call edges", "bold white"),
        ),
        Text.assemble(
            ("delta     : ", "bright_black"),
            (f"+{reindexed} updated, {skipped} unchanged, -{removed} removed ({elapsed_ms:.1f}ms)", "bright_black"),
        ),
    ]
    out.print(
        Panel(
            Group(*lines),
            title=Text("ZEROLEMMA GRAPH INDEX", style="bold white"),
            title_align="left",
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )


def render_graph_report(
    symbol_name: str,
    definitions: Sequence[object],
    callers: Sequence[object],
    callees: Sequence[object],
    neighborhood: object,
    *,
    console: Console | None = None,
) -> None:
    """Render callers, callees, and multi-hop impact neighborhood for `zl graph <symbol>`."""
    out = console or make_console()
    lines: list[Text] = []

    lines.append(Text("Definitions", style="bold white"))
    if definitions:
        for d in definitions:
            min_a = getattr(d, "min_args", 0)
            max_a = getattr(d, "max_args", None)
            arity = f"{min_a}+" if max_a is None else (f"{min_a}" if min_a == max_a else f"{min_a}..{max_a}")
            lines.append(
                Text.assemble(
                    ("  - ", "bright_black"),
                    (f"{getattr(d, 'qualified_name', '')}", "bold white"),
                    (f" ({getattr(d, 'kind', '')}, args:{arity})  ", "bright_black"),
                    (f"{getattr(d, 'file_path', '')}:{getattr(d, 'start_line', 0)}", "white"),
                )
            )
    else:
        lines.append(Text("  (no definition found in index)", style="bright_black"))

    lines.append(Text(""))
    lines.append(Text(f"Callers ({len(callers)})", style="bold white"))
    if callers:
        for c in callers:
            lines.append(
                Text.assemble(
                    ("  <- ", "bold red"),
                    (f"{getattr(c, 'file_path', '')}:{getattr(c, 'line', 0)}", "white"),
                    (f"  {getattr(c, 'caller_symbol', '')}", "bold white"),
                    (f"  calls {getattr(c, 'callee_name', '')}({getattr(c, 'arg_count', 0)} args)", "bright_black"),
                )
            )
    else:
        lines.append(Text("  (no callers found)", style="bright_black"))

    lines.append(Text(""))
    lines.append(Text(f"Callees ({len(callees)})", style="bold white"))
    if callees:
        seen_c: set[tuple[str, int]] = set()
        for c in callees:
            key = (str(getattr(c, "callee_name", "")), int(getattr(c, "line", 0)))
            if key in seen_c:
                continue
            seen_c.add(key)
            lines.append(
                Text.assemble(
                    ("  -> ", "bold green"),
                    (f"{getattr(c, 'callee_name', '')}", "white"),
                    (f"  ({getattr(c, 'caller_file', '')}:{getattr(c, 'line', 0)})", "bright_black"),
                )
            )
    else:
        lines.append(Text("  (no callees found)", style="bright_black"))

    caller_files = getattr(neighborhood, "caller_files", [])
    hops = getattr(neighborhood, "hops", 2)
    lines.append(Text(""))
    lines.append(
        Text.assemble(
            (f"Impact Neighborhood ({hops}-hop): ", "bold white"),
            (
                f"{len(caller_files)} caller {_plural(len(caller_files), 'file')}"
                + (f" [{', '.join(caller_files[:6])}]" if caller_files else ""),
                "bright_black",
            ),
        )
    )

    out.print(
        Panel(
            Group(*lines),
            title=Text(f"ZEROLEMMA GRAPH  |  {symbol_name}", style="bold white"),
            title_align="left",
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )


def render_radar_report(
    report: object,
    *,
    console: Console | None = None,
) -> None:
    """Render live open and installed AI tools detected by `zl radar`."""
    out = console or make_console()
    running = getattr(report, "running_tools", [])
    installed = getattr(report, "installed_tools", [])
    lines: list[Text] = []

    lines.append(Text(f"Open Right Now ({len(running)})", style="bold white"))
    if running:
        for t in running:
            lines.append(
                Text.assemble(
                    ("  [OPEN] ", "bold green"),
                    (f"{t.name:<22}", "bold white"),
                    (f"  {t.integration_mode}", "bright_black"),
                )
            )
    else:
        lines.append(Text("  (no known AI apps open right now)", style="bright_black"))

    lines.append(Text(""))
    lines.append(Text(f"Installed / Repo Configured ({len(installed)})", style="bold white"))
    if installed:
        for t in installed[:15]:
            tag = "[REPO] " if t.configured_in_repo else "[INST] "
            lines.append(
                Text.assemble(
                    (f"  {tag}", "bright_black"),
                    (f"{t.name:<22}", "white"),
                    (f"  {t.integration_mode}", "bright_black"),
                )
            )
        if len(installed) > 15:
            lines.append(Text(f"  ... and {len(installed) - 15} more", style="bright_black"))
    else:
        lines.append(Text("  (none found)", style="bright_black"))

    lines.append(Text(""))
    lines.append(Text("Tip: Run 'zl connect' to wire detected AI tools automatically.", style="dim"))

    out.print(
        Panel(
            Group(*lines),
            title=Text("ZEROLEMMA AI RADAR", style="bold white"),
            title_align="left",
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )


def render_languages_report(
    entries: Sequence[object],
    *,
    total_count: int,
    query: str = "",
    tier_lookup: object = None,
    console: Console | None = None,
) -> None:
    """Render searchable list of ZeroLemma's 250 supported programming languages."""
    out = console or make_console()
    lines: list[Text] = []
    header_text = (
        f"Showing {len(entries)} of {total_count} languages matching '{query}'"
        if query
        else f"{total_count} supported languages (search with: zl languages <name>)"
    )
    lines.append(Text(header_text, style="bright_black"))
    lines.append(Text(""))

    max_rows = 40 if not query else 100
    for item in entries[:max_rows]:
        lid = str(getattr(item, "id", ""))
        dname = str(getattr(item, "display_name", lid))
        exts = " ".join(getattr(item, "extensions", ())[:4])
        tier = tier_lookup(lid) if callable(tier_lookup) else "structural"
        badge = "[tree-sitter]" if tier == "tree-sitter" else "[structural] "
        badge_style = "bold green" if tier == "tree-sitter" else "bright_black"
        lines.append(
            Text.assemble(
                (f"  {badge} ", badge_style),
                (f"{dname:<28}", "white"),
                (f" {exts}", "bright_black"),
            )
        )

    if len(entries) > max_rows:
        lines.append(Text(""))
        lines.append(
            Text(
                f"  ... and {len(entries) - max_rows} more. Filter with 'zl languages <query>' or pass '--json'.",
                style="bright_black",
            )
        )

    out.print(
        Panel(
            Group(*lines),
            title=Text(f"ZEROLEMMA LANGUAGES  |  {total_count} SUPPORTED", style="bold white"),
            title_align="left",
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )


MASCOT_SHOWCASE_CATALOG: tuple[tuple[str, str], ...] = (
    ("look_around", "Calm face -> glance left -> glance right -> blink"),
    ("working", "Smooth monochrome grey shimmer on working... .. ."),
    ("coffee_pop", "Coffee mug POPs right next to him (in & out) with steam"),
    ("typing", "Truecolor half-block pixel sprite typing on a glowing monitor"),
    ("paused", "Sleeping mode (- -) zZ"),
    ("verdicts", "[CLEAN] \\(oo)/ and [BLOCKED] (--)| states"),
)


def _render_pixel_sprite(
    rows: Sequence[str],
    palette: dict[str, tuple[int, int, int]],
    *,
    caption: str = "",
) -> Group:
    """Render a 24-bit truecolor pixel sprite in the terminal using Unicode half-block pixels (▀/▄/█)."""
    height = len(rows)
    padded_rows = list(rows)
    if height % 2 == 1:
        padded_rows.append("." * len(padded_rows[0]))

    lines: list[Text] = []
    mid_line = (len(padded_rows) // 2) // 2
    for row_pair_idx, y in enumerate(range(0, len(padded_rows), 2)):
        top_row = padded_rows[y]
        bot_row = padded_rows[y + 1]
        line = Text()
        for top_ch, bot_ch in zip(top_row, bot_row):
            top_rgb = palette.get(top_ch)
            bot_rgb = palette.get(bot_ch)
            if top_rgb is None and bot_rgb is None:
                line.append(" ")
            elif top_rgb is not None and bot_rgb is None:
                r, g, b = top_rgb
                line.append("\u2580", style=f"rgb({r},{g},{b})")
            elif top_rgb is None and bot_rgb is not None:
                r, g, b = bot_rgb
                line.append("\u2584", style=f"rgb({r},{g},{b})")
            elif top_rgb == bot_rgb:
                r, g, b = top_rgb  # type: ignore[misc]
                line.append("\u2588", style=f"rgb({r},{g},{b})")
            else:
                tr, tg, tb = top_rgb  # type: ignore[misc]
                br, bg, bb = bot_rgb  # type: ignore[misc]
                line.append("\u2580", style=f"rgb({tr},{tg},{tb}) on rgb({br},{bg},{bb})")
        if caption and row_pair_idx == mid_line:
            line.append(f"  {caption}", style="rgb(105,105,105)")
        lines.append(line)
    return Group(*lines)


def _build_coffee_pop_scene(*, unicode_ok: bool) -> list[Group]:
    """Showcase preview of the exact smooth horizontal-sliding 3-row coffee POP animation."""
    frames: list[Group] = []
    idx = 0
    while True:
        ctrl = Text()
        ctrl.append_text(format_working_glow(idx, word="WATCHING"))
        ctrl.append("  |  [P] Pause  [L] Clear  [Q] Stop", style="dim")
        grp = _build_watch_coffee_pop_frame(idx, controls=ctrl, unicode_ok=unicode_ok)
        if grp is None:
            break
        frames.append(grp)
        idx += 1
    return frames


def _build_typing_scene(*, unicode_ok: bool) -> list[Group]:
    """Truecolor half-block pixel sprite (not text characters!) of the mascot typing on a glowing monitor."""
    if not unicode_ok:
        # Non-UTF8 ASCII fallback
        return [
            Group(
                Text("  (  oo  )  +--------+"),
                Text("  _[::::]_  | > zl_  |  typing"),
                Text("            +--------+"),
            )
        ] * 12

    palette: dict[str, tuple[int, int, int]] = {
        "W": (245, 245, 245),  # bright white (eyes / active key / cursor)
        "L": (205, 205, 205),  # light grey (mascot outline / bright code bar)
        "M": (145, 145, 145),  # medium grey (monitor bezel / arms / code bar)
        "D": (70, 70, 76),     # dark grey (keyboard keys / desk)
        "B": (24, 24, 28),     # obsidian interior (mascot face / monitor glass)
        "G": (110, 215, 140),  # soft clean checkmark pixel on final Enter
    }

    def _make_frame(
        *,
        eye_mode: str,
        hand_pose: int,
        lit_key: int,
        code1_len: int,
        code2_len: int,
        cursor_on: bool,
        clean_flash: bool = False,
    ) -> Group:
        # 12 pixel rows x 30 pixel cols -> 6 sleek terminal lines of pure half-block pixel art
        grid = [list("." * 30) for _ in range(12)]

        # 1. Mascot rounded head (cols 2..11, rows 1..7)
        for c in range(4, 10):
            grid[1][c] = "L"
            grid[7][c] = "L"
        for r in range(2, 7):
            grid[r][2] = "L"
            grid[r][11] = "L"
            for c in range(3, 11):
                grid[r][c] = "B"
        grid[2][3] = "L"
        grid[2][10] = "L"
        grid[6][3] = "L"
        grid[6][10] = "L"

        # Eyes inside head
        if eye_mode == "blink":
            grid[4][5] = "W"
            grid[4][6] = "W"
            grid[4][8] = "W"
            grid[4][9] = "W"
        elif eye_mode == "right":
            grid[4][7] = "W"
            grid[4][9] = "W"
        else:
            grid[4][5] = "W"
            grid[4][8] = "W"

        # 2. Mini glowing monitor (cols 16..28, rows 0..7)
        for c in range(16, 29):
            grid[0][c] = "M"
            grid[7][c] = "M"
        for r in range(1, 7):
            grid[r][16] = "M"
            grid[r][28] = "M"
            for c in range(17, 28):
                grid[r][c] = "B"
        # Monitor stand
        grid[8][21] = "D"
        grid[8][22] = "D"
        grid[8][23] = "D"
        for c in range(19, 26):
            grid[9][c] = "D"

        # Glowing code bars on monitor screen
        if clean_flash:
            # Crisp little checkmark pixels on the screen
            for r, c in ((4, 20), (5, 21), (4, 22), (3, 23), (2, 24)):
                grid[r][c] = "G"
        else:
            for c in range(18, min(18 + code1_len, 27)):
                grid[2][c] = "L"
            for c in range(18, min(18 + code2_len, 27)):
                grid[4][c] = "M"
            if cursor_on:
                cur_col = min(18 + code2_len + 1, 26) if code2_len > 0 else min(18 + code1_len + 1, 26)
                cur_row = 4 if code2_len > 0 else 2
                grid[cur_row][cur_col] = "W"

        # 3. Animated hands + illuminated pixel keyboard (cols 3..15, rows 8..10)
        for c in range(3, 16):
            grid[10][c] = "D"
        for c in range(4, 15):
            grid[9][c] = "D"
        if 0 <= lit_key < 9:
            grid[9][5 + lit_key] = "W"
        # Left & right hands tapping up/down
        if hand_pose == 0:
            grid[8][5] = "L"
            grid[8][12] = "M"
        elif hand_pose == 1:
            grid[9][6] = "L"
            grid[8][11] = "L"
        elif hand_pose == 2:
            grid[8][6] = "L"
            grid[9][12] = "L"
        else:
            grid[8][7] = "L"
            grid[8][10] = "L"

        # Sleek desk line
        for c in range(1, 29):
            grid[11][c] = "D"

        return _render_pixel_sprite(["".join(row) for row in grid], palette, caption="typing (pixel sprite)")

    keyframes = [
        _make_frame(eye_mode="center", hand_pose=3, lit_key=-1, code1_len=0, code2_len=0, cursor_on=True),
        _make_frame(eye_mode="right", hand_pose=1, lit_key=1, code1_len=2, code2_len=0, cursor_on=True),
        _make_frame(eye_mode="right", hand_pose=2, lit_key=6, code1_len=4, code2_len=0, cursor_on=False),
        _make_frame(eye_mode="right", hand_pose=1, lit_key=3, code1_len=6, code2_len=0, cursor_on=True),
        _make_frame(eye_mode="right", hand_pose=2, lit_key=7, code1_len=7, code2_len=2, cursor_on=True),
        _make_frame(eye_mode="blink", hand_pose=1, lit_key=2, code1_len=7, code2_len=4, cursor_on=False),
        _make_frame(eye_mode="right", hand_pose=2, lit_key=5, code1_len=7, code2_len=6, cursor_on=True),
        _make_frame(eye_mode="right", hand_pose=1, lit_key=8, code1_len=7, code2_len=7, cursor_on=True),
        _make_frame(eye_mode="center", hand_pose=3, lit_key=8, code1_len=7, code2_len=7, cursor_on=False, clean_flash=True),
        _make_frame(eye_mode="center", hand_pose=3, lit_key=-1, code1_len=7, code2_len=7, cursor_on=False, clean_flash=True),
    ]
    out: list[Group] = []
    for kf in keyframes:
        out.extend([kf, kf])
    return out


def _showcase_frames_for(name: str, *, unicode_ok: bool) -> list[object]:
    """Build the ordered list of Rich renderables for a named mascot animation preview."""
    if name == "coffee_pop":
        return _build_coffee_pop_scene(unicode_ok=unicode_ok)

    if name == "typing":
        return _build_typing_scene(unicode_ok=unicode_ok)

    if name == "look_around":
        center = "(  \u2022\u2022  )/    " if unicode_ok else "(  oo  )/    "
        left = "(\u2022\u2022    )/    " if unicode_ok else "(oo    )/    "
        right = "(    \u2022\u2022)/    " if unicode_ok else "(    oo)/    "
        blink = "(  --  )/    "
        seq = (
            [center] * 5
            + [left] * 8
            + [center] * 3
            + [right] * 8
            + [center] * 4
            + [blink] * 2
            + [center] * 5
        )
        return [Text.assemble((g, "white"), ("  look_around", "bright_black")) for g in seq]

    if name == "working":
        frames: list[object] = []
        for idx in range(36):
            line = Text()
            glyph = get_mascot_glyph("scanning", frame=idx, unicode_ok=unicode_ok)
            line.append(f"{glyph:<13}", style="bold white")
            line.append("  ", style="bright_black")
            line.append_text(format_working_glow(idx))
            frames.append(line)
        return frames

    if name == "paused":
        frames = []
        for idx in range(24):
            line = Text()
            glyph = get_mascot_glyph("paused", frame=idx, unicode_ok=unicode_ok)
            line.append(f"{glyph:<13}", style="yellow")
            line.append("  PAUSED ", style="bold yellow")
            line.append("not watching edits", style="bright_black")
            frames.append(line)
        return frames

    if name == "verdicts":
        clean_glyph = get_mascot_glyph("clean", unicode_ok=unicode_ok)
        blocked_glyph = get_mascot_glyph("blocked", unicode_ok=unicode_ok)
        clean_line = Text.assemble(
            (f"{clean_glyph:<13}", "bold green"),
            ("  [CLEAN] ", "bold green"),
            ("app.py verified (1.4ms)", "white"),
        )
        blocked_line = Text.assemble(
            (f"{blocked_glyph:<13}", "bold red"),
            ("  [BLOCKED] ", "bold red"),
            ("auth.py (2 errors)", "white"),
        )
        return [clean_line] * 12 + [blocked_line] * 12

    raise ValueError(f"Unknown mascot animation: {name!r}")


def play_mascot_animation(
    name: str,
    *,
    console: Console | None = None,
    loops: int = 2,
    frame_delay_s: float = _MASCOT_FRAME_INTERVAL_S,
) -> None:
    """Play one named animation (or `'all'` for every animation back-to-back) live in the terminal."""
    out = console or make_console()
    unicode_ok = supports_unicode_mascot(out)
    names = [item[0] for item in MASCOT_SHOWCASE_CATALOG] if name == "all" else [name]
    repeat = 1 if name == "all" else max(1, loops)

    if frame_delay_s <= 0 or not out.is_terminal:
        for anim_name in names:
            frames = _showcase_frames_for(anim_name, unicode_ok=unicode_ok)
            if frames:
                out.print(frames[len(frames) // 2])
        return

    with Live(
        Text(""),
        console=out,
        refresh_per_second=MASCOT_FPS,
        transient=False,
    ) as live:
        try:
            for anim_name in names:
                frames = _showcase_frames_for(anim_name, unicode_ok=unicode_ok)
                for _ in range(repeat):
                    for frame_text in frames:
                        live.update(frame_text, refresh=True)
                        time.sleep(frame_delay_s)
        except KeyboardInterrupt:
            pass


def render_mascot_menu(*, console: Console | None = None) -> None:
    """Render the interactive `zl mascot` animation picker menu."""
    out = console or make_console()
    lines: list[Text] = [
        Text.assemble(("  [0] ", "bold green"), ("all             ", "bold white"), ("Play every animation back-to-back", "bright_black")),
    ]
    for idx, (anim_id, desc) in enumerate(MASCOT_SHOWCASE_CATALOG, start=1):
        lines.append(
            Text.assemble(
                (f"  [{idx}] ", "bold white"),
                (f"{anim_id:<16}", "white"),
                (desc, "bright_black"),
            )
        )
    lines.append(Text.assemble(("  [Q] ", "bold white"), ("Exit", "white")))

    out.print(
        Panel(
            Group(*lines),
            title=Text("ZEROLEMMA MASCOT  |  ANIMATIONS", style="bold white"),
            title_align="left",
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )
