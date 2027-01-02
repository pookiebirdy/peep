# demo.py — Python 3.11+, peep (ZeroLemma). Zero-risk 1-second live sabotage + atomic auto-revert sandbox demo.

from __future__ import annotations

import tempfile
from pathlib import Path

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text

from zerolemma.ai_feedback import build_ai_paste_message
from zerolemma.config import Config
from zerolemma.reporter import (
    format_mascot_text,
    is_mascot_enabled,
    make_console,
    render_watch_event,
)
from zerolemma.watcher import SabotageWatcher

_PY_BILLING_CLEAN = """\
def calculate_tax(subtotal: float, rate: float = 0.08) -> float:
    if subtotal <= 0:
        return 0.0
    return round(subtotal * rate, 2)


def charge_invoice(customer_id: str, amount: float) -> dict[str, object]:
    if not customer_id or amount <= 0:
        raise ValueError("Invalid charge request")
    tax = calculate_tax(amount)
    total = round(amount + tax, 2)
    return {"customer": customer_id, "total": total, "status": "paid"}
"""

_PY_CHECKOUT_CLEAN = """\
from billing import charge_invoice


def complete_order(customer_id: str, amount: float) -> dict[str, object]:
    return charge_invoice(customer_id, amount)
"""

_PY_BILLING_SABOTAGED = """\
def calculate_tax(subtotal: float, rate: float = 0.08) -> float:
    # ... existing code ...
    return round(subtotal * rate, 2)
"""

_ROBLOX_COMBAT_CLEAN = """\
local Combat = {}

function Combat.dealDamage(player: Player, target: Model, amount: number): number
    if not player or not target then return 0 end
    if amount <= 0 then return 0 end
    local finalDmg = math.clamp(amount, 1, 100)
    target.Health -= finalDmg
    return finalDmg
end

function Combat.verifySpeed(player: Player, speed: number): boolean
    if not player then return false end
    if speed > 32 then
        player:Kick("Speed violation")
        return false
    end
    return true
end

return Combat
"""

_ROBLOX_COMBAT_SABOTAGED = """\
local Combat = {}

function Combat.dealDamage(player: Player, target: Model, amount: number): number
    --[[ ... existing code ... ]]
    return amount
end

return Combat
"""


def _select_box(console: Console) -> box.Box:
    encoding = (console.encoding or "").lower()
    return box.SQUARE if encoding.startswith("utf") else box.ASCII2


def run_demo(
    *,
    roblox: bool = False,
    console: Console | None = None,
    no_mascot: bool = False,
) -> int:
    """Run a self-contained temp-directory demo showing live detection, atomic auto-revert, and AI fix feedback."""
    out = console or make_console()
    show_mascot = is_mascot_enabled(no_mascot=no_mascot, console=out)
    mode_label = "Roblox Studio (Luau)" if roblox else "Python + Cross-File Call Graph"

    header = Text()
    if show_mascot:
        header.append_text(format_mascot_text("idle", console=out, compact_header=True))
        header.append("  ", style="bright_black")
    header.append("peep DEMO", style="bold white")
    header.append("  |  ", style="bright_black")
    header.append(mode_label, style="cyan")

    out.print(
        Panel(
            Group(
                header,
                Text(
                    "Running a real sabotage check in an isolated temp folder (your files are untouched).",
                    style="bright_black",
                ),
            ),
            box=_select_box(out),
            border_style="bright_black",
            padding=(0, 1),
        )
    )

    with tempfile.TemporaryDirectory(prefix="peep-demo-") as tmp:
        root = Path(tmp)
        if roblox:
            target = root / "src" / "Combat.server.luau"
            target.parent.mkdir(parents=True, exist_ok=True)
            clean_src = _ROBLOX_COMBAT_CLEAN
            bad_src = _ROBLOX_COMBAT_SABOTAGED
            target.write_text(clean_src, encoding="utf-8", newline="\n")
        else:
            target = root / "billing.py"
            caller = root / "checkout.py"
            clean_src = _PY_BILLING_CLEAN
            bad_src = _PY_BILLING_SABOTAGED
            target.write_text(clean_src, encoding="utf-8", newline="\n")
            caller.write_text(_PY_CHECKOUT_CLEAN, encoding="utf-8", newline="\n")

        cfg = Config(root=root, auto_revert=True)
        watcher = SabotageWatcher(root, cfg, auto_revert=True)
        snap_count = watcher.snapshots.snapshot_workspace()
        watcher.graph.index_workspace()

        out.print(
            Text.assemble(
                ("  1. ", "bold white"),
                (f"Snapshotted {snap_count} clean file(s) locally.", "white"),
            )
        )
        out.print(
            Text.assemble(
                ("  2. ", "bold white"),
                (
                    f"Simulating AI writing lazy placeholder + deleting a live function in {target.name}...",
                    "yellow",
                ),
            )
        )

        target.write_text(bad_src, encoding="utf-8", newline="\n")
        outcome = watcher.process_file_change(target)
        if outcome is None:
            out.print(Text("Demo failed to trigger watcher.", style="bold red"))
            return 1

        result, quarantine_path = outcome
        reverted_ok = target.read_text(encoding="utf-8") == clean_src

        render_watch_event(
            result,
            quarantine_path=quarantine_path,
            console=out,
            show_mascot=show_mascot,
            verbose=False,
        )

        ai_msg = build_ai_paste_message(
            result,
            auto_reverted=True,
            quarantine_path=quarantine_path,
        )
        out.print(
            Panel(
                Text(ai_msg, style="white"),
                title=Text("Auto-Generated AI Fix Message (.zerolemma/BLOCKED.md)", style="bold white"),
                title_align="left",
                box=_select_box(out),
                border_style="bright_black",
                padding=(0, 1),
            )
        )

        verdict = Text()
        verdict.append("  3. ", style="bold white")
        verdict.append("Verified: ", style="bold green" if reverted_ok else "bold red")
        verdict.append(
            f"{target.name} restored byte-for-byte in {result.elapsed_ms:.1f}ms; "
            "rejected edit quarantined safely.",
            style="white",
        )
        out.print(verdict)
        out.print(
            Text(
                "  Next: run 'peep' inside your project folder (or 'peep doctor' to check your setup).",
                style="bright_black",
            )
        )
        return 0 if (result.status == "BLOCKED" and reverted_ok) else 1
