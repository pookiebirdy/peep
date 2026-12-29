# mass_deletion.py — Python 3.11+, ZeroLemma Gate. ZL005 rule blocking sudden mass deletion of non-empty source lines.

from __future__ import annotations

from typing import TYPE_CHECKING

from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Tree

    from zerolemma.config import Config


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def _non_empty_line_count(source: str) -> int:
    return sum(1 for line in source.splitlines() if line.strip())


class MassDeletionRule:
    """ZL005: Blocks sudden non-empty line-count drops exceeding the configured threshold."""

    rule_id: str = "ZL005"
    name: str = "MASS_DELETION"

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree: Tree,
        after_tree: Tree,
        language: str,
        config: Config,
    ) -> list[Violation]:
        _ = (before_tree, after_tree, language)
        before_count = _non_empty_line_count(before_source)
        after_count = _non_empty_line_count(after_source)

        if before_count < config.min_lines_for_mass_deletion or after_count >= before_count:
            return []

        drop_percent = ((before_count - after_count) / before_count) * 100.0
        if drop_percent <= config.max_line_drop_percent:
            return []

        severity = _active_severity(config, self.rule_id)
        return [
            Violation(
                rule=self.rule_id,
                name=self.name,
                severity=severity,
                file="",
                line=1,
                symbol="",
                message=(
                    f"File dropped from {before_count} to {after_count} non-empty lines "
                    f"(-{drop_percent:.1f}%, limit {config.max_line_drop_percent}%)"
                ),
                fix_hint=(
                    "Restore deleted code or break large refactors into incremental changes; "
                    "raise max_line_drop_percent in zerolemma.toml if intentional."
                ),
                snippet=f"{before_count} -> {after_count} lines (-{drop_percent:.1f}%)",
            )
        ]
