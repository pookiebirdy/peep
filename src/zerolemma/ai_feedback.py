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
SETUP_STATE_FILENAME = "setup.json"
_RULE_START_MARKER = "<!-- zerolemma:start -->"
_RULE_END_MARKER = "<!-- zerolemma:end -->"

AGENT_RULE_BLOCK = (
    f"{_RULE_START_MARKER}\n"
    "## peep / ZeroLemma Gate (Active Code Guard)\n"
    "This repository is protected by peep / ZeroLemma Gate (`peep` / `zl`).\n"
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
            c_sym = caller.get("symbol") or caller.get("caller") or ""
            suffix = f" ({c_sym})" if c_sym else ""
            lines.append(f"- {c_file}:{c_line}{suffix}")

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


def install_cursor_rule_mdc(root: Path) -> Path:
    """Idempotently write `.cursor/rules/peep.mdc` with `alwaysApply: true` for modern Cursor."""
    dest = Path(root).resolve() / ".cursor" / "rules" / "peep.mdc"
    frontmatter = (
        "---\n"
        "description: Active peep / ZeroLemma Gate code-safety rules\n"
        "alwaysApply: true\n"
        "---\n\n"
    )
    _write_text_atomic(dest, frontmatter + AGENT_RULE_BLOCK)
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
    for optional in (
        "knowledge.md",
        "CLAUDE.md",
        ".cursorrules",
        ".windsurfrules",
        "GEMINI.md",
        ".clinerules",
        ".roorules",
        ".github/copilot-instructions.md",
    ):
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


def setup_state_path(root: Path) -> Path:
    """Return `.zerolemma/setup.json` for storing first-time AI connection state."""
    return Path(root).resolve() / ZEROLEMMA_DIR / SETUP_STATE_FILENAME


def load_setup_state(root: Path) -> dict[str, Any]:
    """Load persisted first-time AI setup state for a project, or empty dict if never run."""
    return _load_json_dict(setup_state_path(root))


def save_setup_state(
    root: Path,
    *,
    tools: list[str],
    connected_files: list[str] | None = None,
    skipped: bool = False,
) -> Path:
    """Atomically record completed first-time AI setup for `root`."""
    from zerolemma import __version__

    dest = setup_state_path(root)
    payload: dict[str, Any] = {
        "completed": True,
        "skipped": bool(skipped),
        "tools": list(dict.fromkeys(tools)),
        "connected_files": list(dict.fromkeys(connected_files or [])),
        "version": __version__,
    }
    _write_text_atomic(dest, json.dumps(payload, indent=2) + "\n")
    return dest


def connect_selected_ai_tools(
    root: Path,
    tool_ids: list[str],
) -> dict[str, list[Path]]:
    """Connect only the selected AI tools by installing their exact hooks and rule files."""
    from zerolemma.ai_detect import AI_TOOL_SPECS

    base = Path(root).resolve()
    spec_by_id = {spec.id: spec for spec in AI_TOOL_SPECS}
    normalized = [t.strip().lower() for t in tool_ids if t and t.strip()]

    result: dict[str, list[Path]] = {}
    extra_rules: list[str] = []
    connected_names: list[str] = []

    for tid in normalized:
        if tid in ("claude", "claude-code"):
            result.setdefault("claude", []).append(install_claude_hook(base))
            extra_rules.append("CLAUDE.md")
            connected_names.append("Claude Code")
        elif tid == "cursor":
            result.setdefault("cursor", []).append(install_cursor_hook(base))
            result["cursor"].append(install_cursor_rule_mdc(base))
            extra_rules.append(".cursorrules")
            connected_names.append("Cursor")
        elif tid in ("freebuff", "codebuff"):
            extra_rules.append("knowledge.md")
            connected_names.append("Freebuff" if tid == "freebuff" else "Codebuff")
        elif tid in ("roblox", "roblox-studio"):
            from zerolemma.game_engines import ROBLOX_IGNORE_PATTERNS, _merge_config_ignores

            result.setdefault("roblox", []).append(_merge_config_ignores(base, ROBLOX_IGNORE_PATTERNS))
            extra_rules.append("knowledge.md")
            connected_names.append("Roblox Studio")
        elif tid in ("unity", "unity-editor"):
            from zerolemma.game_engines import UNITY_IGNORE_PATTERNS, _merge_config_ignores

            result.setdefault("unity", []).append(_merge_config_ignores(base, UNITY_IGNORE_PATTERNS))
            extra_rules.append("knowledge.md")
            connected_names.append("Unity")
        elif tid == "windsurf":
            extra_rules.append(".windsurfrules")
            connected_names.append("Windsurf")
        elif tid in ("copilot", "vscode-copilot"):
            extra_rules.append(".github/copilot-instructions.md")
            connected_names.append("VS Code / Copilot")
        elif tid in ("gemini", "gemini-cli"):
            extra_rules.append("GEMINI.md")
            connected_names.append("Gemini CLI")
        elif tid in spec_by_id:
            spec = spec_by_id[tid]
            if spec.rule_file:
                extra_rules.append(spec.rule_file)
            connected_names.append(spec.name)
        else:
            connected_names.append(tid)

    rule_paths = install_agent_rules(base, extra_rule_files=list(dict.fromkeys(extra_rules)))
    result["rules"] = rule_paths

    all_files = [
        p.relative_to(base).as_posix()
        for group in result.values()
        for p in group
    ]
    save_setup_state(
        base,
        tools=connected_names or ["AGENTS.md"],
        connected_files=all_files,
        skipped=False,
    )
    return result


def connect_all_ai_tools(
    root: Path,
    *,
    auto_detect: bool = True,
) -> dict[str, list[Path]]:
    """Install Claude Code PreToolUse hook, Cursor hook, and AI agent rules tailored to detected open tools."""
    from zerolemma.ai_detect import detect_ai_tools, detected_rule_files

    base = Path(root).resolve()
    extra_rules: list[str] = []
    detected_names: list[str] = ["Claude Code", "Cursor"]
    if auto_detect:
        try:
            report = detect_ai_tools(base)
            # Wire rule files for any currently RUNNING AI tool (keeps repo clean of unused dotfiles).
            running_only = [t.rule_file for t in report.running_tools if t.rule_file]
            extra_rules = list(dict.fromkeys(running_only)) or detected_rule_files(report)[:0]
            for t in report.running_tools:
                if t.name not in detected_names:
                    detected_names.append(t.name)
        except Exception:
            extra_rules = []

    installed = {
        "claude": [install_claude_hook(base)],
        "cursor": [install_cursor_hook(base), install_cursor_rule_mdc(base)],
        "rules": install_agent_rules(base, extra_rule_files=extra_rules),
    }
    all_files = [
        p.relative_to(base).as_posix()
        for group in installed.values()
        for p in group
    ]
    save_setup_state(base, tools=detected_names, connected_files=all_files, skipped=False)
    return installed
