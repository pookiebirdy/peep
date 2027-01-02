# updater.py — Python 3.11+, peep (ZeroLemma). Self-check against PyPI and one-confirm auto-updater.

from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional

from rich.console import Console
from rich.text import Text

from zerolemma import __version__
from zerolemma.reporter import make_console, render_error, render_notice

PYPI_JSON_URL = "https://pypi.org/pypi/zerolemma/json"
_FETCH_TIMEOUT_S = 4.0
_VERSION_PART_RE = re.compile(r"\d+")

FetchLatestFunc = Callable[[], Optional[str]]
PromptFunc = Callable[[str], str]
RunCmdFunc = Callable[[list[str]], tuple[int, str]]


@dataclass(frozen=True, slots=True)
class UpdateResult:
    """Structured outcome of an update check or upgrade attempt."""

    status: str  # "updated" | "up_to_date" | "cancelled" | "failed"
    current_version: str
    latest_version: Optional[str] = None
    message: str = ""


def parse_version_tuple(version: str) -> tuple[int, ...]:
    """Parse a semantic version string like '0.4.1' into an integer tuple for safe comparison."""
    nums = _VERSION_PART_RE.findall(version)
    return tuple(int(n) for n in nums) if nums else (0,)


def is_newer_version(latest: str, current: str = __version__) -> bool:
    """Return True if `latest` is strictly newer than `current`."""
    return parse_version_tuple(latest) > parse_version_tuple(current)


def fetch_latest_pypi_version(*, timeout: float = _FETCH_TIMEOUT_S) -> Optional[str]:
    """Fetch the latest published `zerolemma` version string from PyPI, or None on network error."""
    req = urllib.request.Request(
        PYPI_JSON_URL,
        headers={"User-Agent": f"peep/{__version__}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None
    info = payload.get("info") if isinstance(payload, dict) else None
    ver = info.get("version") if isinstance(info, dict) else None
    return str(ver).strip() if isinstance(ver, str) and ver.strip() else None


def detect_upgrade_command(executable: Optional[str] = None) -> list[str]:
    """Pick the cleanest upgrade command for how peep was installed (pipx, uv tool, or pip)."""
    exe = (executable or sys.executable).lower()
    if "pipx" in exe:
        return ["pipx", "upgrade", "zerolemma"]
    if "uv" in exe and "tools" in exe:
        return ["uv", "tool", "upgrade", "zerolemma"]
    return [executable or sys.executable, "-m", "pip", "install", "--upgrade", "zerolemma"]


def _run_upgrade_subprocess(cmd: list[str]) -> tuple[int, str]:
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120.0,
            check=False,
            creationflags=no_window,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    output = (proc.stderr or proc.stdout or "").strip()
    return proc.returncode, output


def run_interactive_update(
    *,
    console: Optional[Console] = None,
    prompt_fn: Optional[PromptFunc] = None,
    fetch_latest_fn: Optional[FetchLatestFunc] = None,
    run_cmd_fn: Optional[RunCmdFunc] = None,
    current_version: str = __version__,
    auto_yes: bool = False,
    force: bool = False,
) -> UpdateResult:
    """Check PyPI, ask a simple [Y/n] confirmation, and upgrade peep automatically in place."""
    out = console or make_console()
    ask = prompt_fn or input
    fetcher = fetch_latest_fn or fetch_latest_pypi_version
    runner = run_cmd_fn or _run_upgrade_subprocess

    out.print(Text("Checking for peep updates...", style="bright_black"))
    latest = fetcher()

    if latest is not None and not is_newer_version(latest, current_version) and not force:
        render_notice(
            "UP TO DATE",
            f"You already have the latest version (peep v{current_version}).",
            console=out,
        )
        return UpdateResult(
            status="up_to_date",
            current_version=current_version,
            latest_version=latest,
            message="Already up to date",
        )

    if latest is not None:
        if is_newer_version(latest, current_version):
            out.print(
                Text.assemble(
                    ("Update available: ", "bold green"),
                    (f"v{current_version}", "bright_black"),
                    (" -> ", "white"),
                    (f"v{latest}", "bold white"),
                )
            )
            prompt_text = f"Do you want to update to v{latest} now? [Y/n]: "
        else:
            prompt_text = f"Reinstall peep v{latest} now? [Y/n]: "
    else:
        out.print(
            Text(
                "Could not check PyPI right now (offline or network blocked).",
                style="yellow",
            )
        )
        prompt_text = "Do you want to try updating anyway? [Y/n]: "

    if not auto_yes:
        try:
            answer = ask(prompt_text).strip().lower()
        except (EOFError, KeyboardInterrupt):
            render_notice("CANCELLED", "Update cancelled.", tag_style="bright_black", console=out)
            return UpdateResult(
                status="cancelled",
                current_version=current_version,
                latest_version=latest,
                message="Cancelled",
            )
        if answer not in ("", "y", "yes"):
            render_notice("CANCELLED", "Update cancelled.", tag_style="bright_black", console=out)
            return UpdateResult(
                status="cancelled",
                current_version=current_version,
                latest_version=latest,
                message="Cancelled",
            )

    cmd = detect_upgrade_command()
    out.print(Text("Updating peep...", style="bright_black"))
    rc, output = runner(cmd)
    if rc != 0:
        tail = output.splitlines()[-1] if output else f"exit code {rc}"
        render_error(f"Auto-update failed: {tail}", console=out)
        return UpdateResult(
            status="failed",
            current_version=current_version,
            latest_version=latest,
            message=tail,
        )

    target_label = f"v{latest}" if latest else "latest"
    render_notice(
        "UPDATED",
        f"peep updated to {target_label}! Restart 'peep' to use the new version.",
        console=out,
    )
    return UpdateResult(
        status="updated",
        current_version=current_version,
        latest_version=latest,
        message=f"Updated to {target_label}",
    )
