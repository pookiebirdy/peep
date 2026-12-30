# error_swallow.py — Python 3.11+, ZeroLemma Gate. ZL003 AST rule blocking newly introduced error-swallowing handlers.

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from zerolemma.parser import (
    COMMENT_NODE_TYPES,
    SymbolInfo,
    extract_symbols,
    get_line_snippet,
    node_line,
    node_text,
    walk_nodes,
)
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Node, Tree

    from zerolemma.config import Config


@dataclass(frozen=True, slots=True)
class _SwallowFinding:
    line: int
    symbol: str
    try_key: str
    reason: str


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def _handler_body(handler: Node, language: str) -> Node | None:
    if language == "python":
        for child in handler.children:
            if child.type == "block":
                return child
        return None
    return handler.child_by_field_name("body")


_LITERAL_NOOP_TYPES: frozenset[str] = frozenset(
    {"ellipsis", "none", "true", "false", "integer", "float", "string", "null", "undefined", "number", "number_literal", "string_literal"}
)


def _is_discard_assignment(expr: Node, source_bytes: bytes, language: str) -> bool:
    if language == "python" and expr.type == "assignment":
        left = expr.child_by_field_name("left")
        right = expr.child_by_field_name("right")
        if left is not None and node_text(left, source_bytes).strip() == "_":
            if right is not None and right.type in ("identifier", *_LITERAL_NOOP_TYPES):
                return True
    if language == "csharp" and expr.type == "assignment_expression":
        left = expr.child_by_field_name("left")
        right = expr.child_by_field_name("right")
        if left is not None and node_text(left, source_bytes).strip() == "_":
            if right is not None and right.type in ("identifier", *_LITERAL_NOOP_TYPES):
                return True
    return False


def _swallow_reason(body: Node, source_bytes: bytes, language: str) -> str | None:
    has_comments = False
    statements: list[Node] = []
    for child in body.named_children:
        if child.type in COMMENT_NODE_TYPES:
            has_comments = True
            continue
        if child.type == "empty_statement":
            continue
        if language == "cpp" and child.type == "expression_statement" and len(child.named_children) == 0:
            continue
        statements.append(child)

    if not statements:
        return "comments-only handler" if has_comments else "empty handler"

    for stmt in statements:
        if language == "python":
            if stmt.type in ("pass_statement", "continue_statement", "delete_statement"):
                continue
            if stmt.type == "expression_statement" and len(stmt.named_children) == 1:
                child_expr = stmt.named_children[0]
                if child_expr.type in (*_LITERAL_NOOP_TYPES, "identifier"):
                    continue
                if _is_discard_assignment(child_expr, source_bytes, language):
                    continue
            if stmt.type == "return_statement" and len(stmt.named_children) == 0:
                continue
            return None
        else:
            if stmt.type in ("continue_statement",):
                continue
            if stmt.type == "return_statement" and len(stmt.named_children) == 0:
                continue
            if stmt.type == "expression_statement" and len(stmt.named_children) == 1:
                inner = stmt.named_children[0]
                if inner.type in ("unary_expression", "cast_expression"):
                    # Catches JS/TS `void e;` or C++ `(void)e;` silent no-op discard
                    if inner.children and inner.children[0].type == "void":
                        continue
                if _is_discard_assignment(inner, source_bytes, language):
                    continue
            return None

    return "no-op or bare-return handler"


def _enclosing_symbol(node: Node, symbols: list[SymbolInfo]) -> str:
    best_name = "<module>"
    best_span = 1 << 60
    start = node.start_byte
    end = node.end_byte
    for sym in symbols:
        s_start = sym.node.start_byte
        s_end = sym.node.end_byte
        if s_start <= start and end <= s_end:
            span = s_end - s_start
            if span < best_span:
                best_span = span
                best_name = sym.qualified_name
    return best_name


def _try_body_key(handler: Node, source_bytes: bytes) -> str:
    parent = handler.parent
    if parent is not None:
        try_body = parent.child_by_field_name("body")
        if try_body is not None:
            return " ".join(node_text(try_body, source_bytes).split())
    return ""


def _is_python_suppress_with(node: Node, source_bytes: bytes) -> bool:
    if node.type != "with_statement":
        return False
    for child in node.named_children:
        if child.type == "with_clause":
            for item in walk_nodes(child):
                if item.type == "call":
                    fn = item.child_by_field_name("function")
                    if fn is not None:
                        fn_text = node_text(fn, source_bytes).strip()
                        if fn_text == "suppress" or fn_text.endswith(".suppress"):
                            return True
    return False


def _collect_swallowing(tree: Tree, source_bytes: bytes, language: str) -> list[_SwallowFinding]:
    target_type = "except_clause" if language == "python" else "catch_clause"
    symbols = extract_symbols(tree, source_bytes, language)
    findings: list[_SwallowFinding] = []
    for node in walk_nodes(tree.root_node):
        if language == "python" and _is_python_suppress_with(node, source_bytes):
            body_node = node.child_by_field_name("body")
            key = " ".join(node_text(body_node, source_bytes).split()) if body_node is not None else ""
            findings.append(
                _SwallowFinding(
                    line=node_line(node),
                    symbol=_enclosing_symbol(node, symbols),
                    try_key=key,
                    reason="contextlib.suppress() silently swallows exceptions",
                )
            )
            continue
        if node.type != target_type:
            continue
        body = _handler_body(node, language)
        if body is None:
            continue
        reason = _swallow_reason(body, source_bytes, language)
        if reason is None:
            continue
        findings.append(
            _SwallowFinding(
                line=node_line(node),
                symbol=_enclosing_symbol(node, symbols),
                try_key=_try_body_key(node, source_bytes),
                reason=reason,
            )
        )
    return findings


class ErrorSwallowRule:
    """ZL003: Blocks newly introduced empty, pass, ellipsis, or bare-return exception handlers."""

    rule_id: str = "ZL003"
    name: str = "ERROR_SWALLOWED"

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree: Tree,
        after_tree: Tree,
        language: str,
        config: Config,
    ) -> list[Violation]:
        before_bytes = before_source.encode("utf-8", errors="replace")
        after_bytes = after_source.encode("utf-8", errors="replace")

        before_by_scope: dict[str, list[_SwallowFinding]] = defaultdict(list)
        for item in _collect_swallowing(before_tree, before_bytes, language):
            before_by_scope[item.symbol].append(item)

        after_by_scope: dict[str, list[_SwallowFinding]] = defaultdict(list)
        for item in _collect_swallowing(after_tree, after_bytes, language):
            after_by_scope[item.symbol].append(item)

        severity = _active_severity(config, self.rule_id)
        violations: list[Violation] = []

        for scope, after_items in after_by_scope.items():
            before_items = before_by_scope.get(scope, [])
            excess = len(after_items) - len(before_items)
            if excess <= 0:
                continue

            before_keys: Counter[str] = Counter(item.try_key for item in before_items)
            unmatched: list[_SwallowFinding] = []
            for item in after_items:
                if before_keys[item.try_key] > 0:
                    before_keys[item.try_key] -= 1
                else:
                    unmatched.append(item)

            for item in unmatched[-excess:]:
                violations.append(
                    Violation(
                        rule=self.rule_id,
                        name=self.name,
                        severity=severity,
                        file="",
                        line=item.line,
                        symbol=item.symbol,
                        message=f"Newly introduced swallowing exception handler in '{item.symbol}' ({item.reason})",
                        fix_hint=(
                            "Log, re-raise, handle the failure, or return an explicit fallback value "
                            "instead of silently swallowing the exception."
                        ),
                        snippet=get_line_snippet(after_source, item.line),
                    )
                )

        return violations
