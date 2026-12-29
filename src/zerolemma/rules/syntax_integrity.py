# syntax_integrity.py — Python 3.11+, ZeroLemma Gate. ZL000 syntax-integrity gate preventing Tree-sitter error cascades.

from __future__ import annotations

from typing import TYPE_CHECKING

from zerolemma.parser import get_line_snippet, node_line
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Node, Tree

    from zerolemma.config import Config

MAX_REPORTED_SYNTAX_ERRORS = 5


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def collect_syntax_error_nodes(tree: Tree) -> list[Node]:
    """Return top-level Tree-sitter ERROR and MISSING nodes without duplicating nested errors."""
    if not tree.root_node.has_error:
        return []

    found: list[Node] = []
    stack: list[Node] = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            found.append(node)
            continue
        if not node.has_error:
            continue
        children = node.children
        for idx in range(len(children) - 1, -1, -1):
            stack.append(children[idx])
    return found


class SyntaxIntegrityRule:
    """ZL000: Blocks newly introduced syntax errors and short-circuits downstream AST diff cascades."""

    rule_id: str = "ZL000"
    name: str = "SYNTAX_BROKEN"

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree: Tree,
        after_tree: Tree,
        language: str,
        config: Config,
    ) -> list[Violation]:
        if before_tree.root_node.has_error or not after_tree.root_node.has_error:
            return []

        error_nodes = collect_syntax_error_nodes(after_tree)
        if not error_nodes:
            return []

        severity = _active_severity(config, self.rule_id)
        violations: list[Violation] = []
        seen_positions: set[tuple[int, int]] = set()

        for node in error_nodes:
            line = node_line(node)
            col = node.start_point[1] + 1
            pos = (line, col)
            if pos in seen_positions:
                continue
            seen_positions.add(pos)

            if node.is_missing:
                kind_msg = f"Missing expected syntax token '{node.type}' at line {line}, col {col}"
            else:
                kind_msg = f"Syntax error introduced at line {line}, col {col}"

            violations.append(
                Violation(
                    rule=self.rule_id,
                    name=self.name,
                    severity=severity,
                    file="",
                    line=line,
                    symbol="",
                    message=kind_msg,
                    fix_hint=(
                        "Fix the broken syntax (missing brace, parenthesis, colon, or delimiter) "
                        "so the file parses cleanly."
                    ),
                    snippet=get_line_snippet(after_source, line),
                )
            )
            if len(violations) >= MAX_REPORTED_SYNTAX_ERRORS:
                break

        return violations
