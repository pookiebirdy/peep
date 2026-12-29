# ai_feedback.py — Python 3.11+, ZeroLemma Gate. AI-facing block notices, clipboard helper, and 1-click hook installers.

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from zerolemma.reporter import build_denial_summary, build_override_hint
from zerolemma.rules.base import CheckResult
from zerolemma.snapshots import ZEROLEMMA_DIR, _write_text_atomic

BLOCKED_NOTICE_FILENAME = "BLOCKED.md"
_RULE_START_MARKER = "<!-- zerolemma:start -->"
_RULE_END_MARKER = "<!-- zerolemma:end -->"

AGENT_RULE_BLOCK = (
    f"{_RULE_START_MARKER}\n"
    "## ZeroLemma Gate (Active Code Guard)\n"
    "This repository is protected by ZeroLemma Gate (`zl`).\n"
    "- Never replace existing code with `// ... existing code ...` placeholders, silently delete unrelated functions, swallow errors with empty `except`/`catch` blocks, or delete test assertions.\n"
    "- If a file edit is blocked, reverted, or `.zerolemma/BLOCKED.md` exists, **read `.zerolemma/BLOCKED.md` immediately**, fix every listed violation, and re-apply only the requested change.\n"
    f"{_RULE_END_MARKER}\n"
)


def blocked_notice_path(root: Path) -> Path:
    """Return the path to `.zerolemma/BLOCKED.md` inside `root`."""
    return Path(root).resolve() / ZEROLEMMA_DIR / BLOCKED_NOTICE_FILENAME


def build_ai_paste_message(
    result: CheckResult,
    *,
    auto_reverted: bool = False,
    quarantine_path: Path | None = None,
) -> str:
    """Build a crisp, paste-ready message telling an AI assistant exactly why its edit was blocked."""
    blocking = [v for v in result.violations if v.severity == "error"]
    items = blocking if blocking else list(result.violations)
    status_note = (
        "File was automatically reverted to the last clean version."
        if auto_reverted
        else "Edit was flagged and blocked by ZeroLemma Gate."
    )

    lines: list[str] = [
        f"[ZeroLemma Gate BLOCKED your edit to {result.file}]",
        f"Status: {status_note}",
        f"Summary: {build_denial_summary(result.violations, file_path=result.file)}",
        "",
        "Violations to fix:",
    ]

    for idx, v in enumerate(items[:8], start=1):
        sym = f" ({v.symbol})" if v.symbol else ""
        lines.append(f"{idx}. [{v.rule}] line {v.line}{sym}: {v.message}")
        if v.fix_hint:
            lines.append(f"   Fix: {v.fix_hint}")

    if len(items) > 8:
        lines.append(f"... plus {len(items) - 8} additional violation(s).")

    if result.blast_radius.broken_callers:
        lines.append("")
        lines.append("Broken callers across the repo:")
        for caller in result.blast_radius.broken_callers[:6]:
            c_file = caller.get("file", "")
            c_line = caller.get("line", 0)
            c_sym = caller.get("caller", "")
            lines.append(f"- {c_file}:{c_line} ({c_sym})")

    if quarantine_path is not None:
        lines.append("")
        lines.append(f"Rejected edit saved at: {quarantine_path}")

    lines.append("")
    lines.append(
        "Action required: Re-apply ONLY the requested change cleanly without deleting unrelated "
        "symbols/blocks, swallowing exceptions, or adding truncation placeholders."
    )
    lines.append(build_override_hint(result.file))
    return "\n".join(lines)


def write_blocked_notice(
    root: Path,
    blocked_items: dict[str, tuple[CheckResult, Path | None]],
    *,
    auto_reverted: bool = False,
) -> Path | None:
    """Atomically write `.zerolemma/BLOCKED.md` for AI agents, or delete it when nothing is blocked."""
    notice_path = blocked_notice_path(root)
    if not blocked_items:
        clear_blocked_notice(root)
        return None

    sections: list[str] = [
        "# ZeroLemma Gate — Active Blocked Edit Notice",
        "",
        "STOP: One or more recent edits were **BLOCKED** by ZeroLemma Gate (`zl`).",
        "Read the violations below, undo the sabotage, and re-apply only the requested change.",
        "",
    ]
    for rel_key in sorted(blocked_items):
        res, qpath = blocked_items[rel_key]
        sections.append("---")
        sections.append("")
        sections.append(
            build_ai_paste_message(
                res,
                auto_reverted=auto_reverted,
                quarantine_path=qpath,
            )
        )
        sections.append("")

    _write_text_atomic(notice_path, "\n".join(sections))
    return notice_path


def clear_blocked_notice(root: Path) -> None:
    """Remove `.zerolemma/BLOCKED.md` if present."""
    try:
        blocked_notice_path(root).unlink(missing_ok=True)
    except OSError:
        pass


def _copy_clipboard_windows(text: str) -> bool:
    import ctypes
    from ctypes import wintypes

    cf_unicodetext = 13
    gmem_moveable = 0x0002

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    raw = (text + "\x00").encode("utf-16-le")
    hmem = kernel32.GlobalAlloc(gmem_moveable, len(raw))
    if not hmem:
        return False

    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        kernel32.GlobalFree(hmem)
        return False
    try:
        ctypes.memmove(ptr, raw, len(raw))
    finally:
        kernel32.GlobalUnlock(hmem)

    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(hmem)
        return False
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(cf_unicodetext, hmem):
            kernel32.GlobalFree(hmem)
            return False
        # Clipboard owns hmem once SetClipboardData succeeds.
        return True
    finally:
        user32.CloseClipboard()


def copy_to_clipboard(text: str) -> bool:
    """Copy UTF-8 text to the OS clipboard without external packages; returns True on success."""
    if sys.platform == "win32":
        try:
            return _copy_clipboard_windows(text)
        except Exception:
            return False

    commands: list[list[str]]
    if sys.platform == "darwin":
        commands = [["pbcopy"]]
    else:
        commands = [
            ["wl-copy"],
            ["xclip", "-selection", "clipboard"],
            ["xsel", "--clipboard", "--input"],
        ]

    for cmd in commands:
        if shutil.which(cmd[0]) is None:
            continue
        try:
            proc = subprocess.run(
                cmd,
                input=text.encode("utf-8"),
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                return True
        except OSError:
            continue
    return False


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def install_claude_hook(root: Path) -> Path:
    """Idempotently install ZeroLemma PreToolUse hook into `.claude/settings.local.json`."""
    dest = Path(root).resolve() / ".claude" / "settings.local.json"
    data = _load_json_dict(dest)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    pre_list = hooks.setdefault("PreToolUse", [])
    if not isinstance(pre_list, list):
        pre_list = []
        hooks["PreToolUse"] = pre_list

    already = any(
        isinstance(entry, dict)
        and any(
            isinstance(h, dict) and str(h.get("command", "")).strip() == "zl hook"
            for h in entry.get("hooks", [])
            if isinstance(entry.get("hooks"), list)
        )
        for entry in pre_list
    )
    if not already:
        pre_list.append(
            {
                "matcher": "Edit|Write|MultiEdit",
                "hooks": [{"type": "command", "command": "zl hook"}],
            }
        )
    _write_text_atomic(dest, json.dumps(data, indent=2) + "\n")
    return dest


def install_cursor_hook(root: Path) -> Path:
    """Idempotently install ZeroLemma afterFileEdit hook into `.cursor/hooks.json`."""
    dest = Path(root).resolve() / ".cursor" / "hooks.json"
    data = _load_json_dict(dest)
    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    after_list = hooks.setdefault("afterFileEdit", [])
    if not isinstance(after_list, list):
        after_list = []
        hooks["afterFileEdit"] = after_list

    already = any(
        isinstance(entry, dict) and str(entry.get("command", "")).strip() == "zl hook"
        for entry in after_list
    )
    if not already:
        after_list.append({"command": "zl hook"})
    _write_text_atomic(dest, json.dumps(data, indent=2) + "\n")
    return dest


def _upsert_agent_rule_file(path: Path) -> Path:
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    if _RULE_START_MARKER in existing and _RULE_END_MARKER in existing:
        start = existing.index(_RULE_START_MARKER)
        end = existing.index(_RULE_END_MARKER) + len(_RULE_END_MARKER)
        if end < len(existing) and existing[end : end + 1] == "\n":
            end += 1
        updated = existing[:start] + AGENT_RULE_BLOCK + existing[end:]
    elif existing:
        sep = "\n\n" if not existing.endswith("\n\n") else ""
        updated = existing.rstrip("\n") + sep + AGENT_RULE_BLOCK
    else:
        updated = AGENT_RULE_BLOCK
    _write_text_atomic(path, updated)
    return path


def install_agent_rules(
    root: Path,
    *,
    extra_rule_files: list[str] | None = None,
) -> list[Path]:
    """Install/update the ZeroLemma notice rule in AGENTS.md, existing rule files, and detected tool rules."""
    base = Path(root).resolve()
    targets: list[Path] = [base / "AGENTS.md"]
    seen: set[Path] = {targets[0]}
    for optional in ("CLAUDE.md", ".cursorrules", ".windsurfrules", "GEMINI.md", ".clinerules", ".roorules"):
        candidate = base / optional
        if candidate.is_file() and candidate not in seen:
            targets.append(candidate)
            seen.add(candidate)
    if extra_rule_files:
        for rel in extra_rule_files:
            candidate = (base / rel).resolve()
            try:
                candidate.relative_to(base)
            except ValueError:
                continue
            if candidate not in seen:
                targets.append(candidate)
                seen.add(candidate)
    return [_upsert_agent_rule_file(p) for p in targets]


def connect_all_ai_tools(
    root: Path,
    *,
    auto_detect: bool = True,
) -> dict[str, list[Path]]:
    """Install Claude Code PreToolUse hook, Cursor hook, and AI agent rules tailored to detected open tools."""
    from zerolemma.ai_detect import detect_ai_tools, detected_rule_files

    base = Path(root).resolve()
    extra_rules: list[str] = []
    if auto_detect:
        try:
            report = detect_ai_tools(base)
            # Wire rule files for any currently RUNNING AI tool (keeps repo clean of unused dotfiles).
            running_only = [t.rule_file for t in report.running_tools if t.rule_file]
            extra_rules = list(dict.fromkeys(running_only)) or detected_rule_files(report)[:0]
        except Exception:
            extra_rules = []

    return {
        "claude": [install_claude_hook(base)],
        "cursor": [install_cursor_hook(base)],
        "rules": install_agent_rules(base, extra_rule_files=extra_rules),
    }
