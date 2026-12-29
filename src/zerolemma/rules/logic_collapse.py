# logic_collapse.py — Python 3.11+, ZeroLemma Gate. ZL006 AST rule blocking cyclomatic complexity collapse and stubbing.

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from zerolemma.parser import (
    COMMENT_NODE_TYPES,
    SymbolInfo,
    extract_symbols,
    get_line_snippet,
    node_text,
    walk_nodes,
)
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Node, Tree

    from zerolemma.config import Config

MIN_BEFORE_COMPLEXITY = 4
COMPLEXITY_DROP_THRESHOLD = 0.60

_CALLABLE_KINDS: frozenset[str] = frozenset({"function", "method", "constructor"})

_DECISION_NODE_TYPES: frozenset[str] = frozenset(
    {
        "if_statement",
        "elif_clause",
        "for_statement",
        "for_in_statement",
        "for_range_loop",
        "foreach_statement",
        "while_statement",
        "do_statement",
        "case_clause",
        "switch_case",
        "switch_section",
        "except_clause",
        "catch_clause",
        "conditional_expression",
        "ternary_expression",
        "if_clause",
    }
)

_BOOL_OPS: frozenset[str] = frozenset({"&&", "||", "??", "and", "or"})

_SCALAR_LITERAL_TYPES: frozenset[str] = frozenset(
    {
        "true",
        "false",
        "none",
        "null",
        "null_literal",
        "undefined",
        "boolean_literal",
        "integer",
        "float",
        "number",
        "number_literal",
        "integer_literal",
        "real_literal",
        "string",
        "string_literal",
        "template_string",
        "char_literal",
        "character_literal",
        "ellipsis",
    }
)

_CONTAINER_LITERAL_TYPES: frozenset[str] = frozenset(
    {
        "list",
        "array",
        "tuple",
        "set",
        "dictionary",
        "object",
        "pair",
        "initializer_list",
        "array_creation_expression",
        "implicit_array_creation_expression",
        "collection_expression",
    }
)


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def cyclomatic_complexity(node: Node, source_bytes: bytes, language: str) -> int:
    """Compute cyclomatic complexity (1 + control-flow decision points) inside `node`."""
    complexity = 1
    for current in walk_nodes(node):
        ntype = current.type
        if ntype in _DECISION_NODE_TYPES:
            complexity += 1
        elif language == "python" and ntype == "boolean_operator":
            complexity += 1
        elif ntype == "binary_expression":
            op = current.child_by_field_name("operator")
            if op is not None and node_text(op, source_bytes).strip() in _BOOL_OPS:
                complexity += 1
    return complexity


def _is_pure_literal_expr(node: Node, source_bytes: bytes, depth: int = 0) -> bool:
    if depth > 6:
        return False
    ntype = node.type
    if ntype in _SCALAR_LITERAL_TYPES:
        return True
    if ntype == "unary_operator" or ntype == "unary_expression":
        named = node.named_children
        return len(named) == 1 and _is_pure_literal_expr(named[0], source_bytes, depth + 1)
    if ntype == "parenthesized_expression":
        named = node.named_children
        return len(named) == 1 and _is_pure_literal_expr(named[0], source_bytes, depth + 1)
    if ntype in _CONTAINER_LITERAL_TYPES:
        for child in node.named_children:
            if child.type in COMMENT_NODE_TYPES:
                continue
            if ntype in ("dictionary", "object") and child.type == "pair":
                val = child.child_by_field_name("value")
                key = child.child_by_field_name("key")
                if key is not None and key.type not in (
                    "string",
                    "string_literal",
                    "property_identifier",
                    "identifier",
                    "number",
                    "integer",
                ):
                    return False
                if val is not None and not _is_pure_literal_expr(val, source_bytes, depth + 1):
                    return False
                continue
            if not _is_pure_literal_expr(child, source_bytes, depth + 1):
                return False
        return True
    return False


def _is_trivial_stub_body(body: Node, source_bytes: bytes, language: str) -> bool:
    """Return True if a function body was replaced with a pass, ellipsis, or hardcoded literal stub."""
    statements: list[Node] = []
    for idx, child in enumerate(body.named_children):
        if child.type in COMMENT_NODE_TYPES or child.type == "empty_statement":
            continue
        if (
            language == "python"
            and idx == 0
            and child.type == "expression_statement"
            and len(child.named_children) == 1
            and child.named_children[0].type == "string"
        ):
            # Ignore leading Python docstring.
            continue
        if language == "cpp" and child.type == "expression_statement" and len(child.named_children) == 0:
            continue
        statements.append(child)

    if not statements:
        return True
    if len(statements) > 1:
        return False

    stmt = statements[0]
    if stmt.type == "pass_statement":
        return True
    if (
        stmt.type == "expression_statement"
        and len(stmt.named_children) == 1
        and stmt.named_children[0].type == "ellipsis"
    ):
        return True
    if stmt.type == "return_statement":
        if len(stmt.named_children) == 0:
            return True
        if len(stmt.named_children) == 1:
            return _is_pure_literal_expr(stmt.named_children[0], source_bytes)
        return False
    if stmt.type in ("raise_statement", "throw_statement"):
        raw = node_text(stmt, source_bytes).lower()
        return "notimplemented" in raw or "not implemented" in raw
    return False


def _extract_called_names(node: Node, source_bytes: bytes) -> set[str]:
    names: set[str] = set()
    for current in walk_nodes(node):
        if current.type in ("call", "call_expression", "invocation_expression"):
            fn = current.child_by_field_name("function")
            if fn is not None:
                raw = node_text(fn, source_bytes).strip()
                leaf = raw.split(".")[-1].split("::")[-1].split("->")[-1].strip()
                if leaf:
                    names.add(leaf)
    return names


def _extract_lookup_tables(tree: Tree, source_bytes: bytes) -> dict[str, int]:
    """Find dict/object map literals with >=3 entries (module or local) for table-driven dispatch equivalence."""
    tables: dict[str, int] = {}
    for node in walk_nodes(tree.root_node):
        if node.type in ("assignment", "variable_declarator"):
            name_node = node.child_by_field_name("left") or node.child_by_field_name("name")
            val_node = node.child_by_field_name("right") or node.child_by_field_name("value")
            if name_node is None or val_node is None:
                continue
            if val_node.type in ("dictionary", "object"):
                pair_count = sum(1 for c in val_node.named_children if c.type == "pair")
                if pair_count >= 3:
                    var_name = node_text(name_node, source_bytes).strip()
                    if var_name:
                        tables[var_name] = pair_count
    return tables


def _table_dispatch_bonus(after_body: Node, after_bytes: bytes, tables: dict[str, int]) -> int:
    """Credit table-driven dispatch when after_body looks up into a >=3-entry map/dict."""
    if not tables:
        return 0
    body_text = node_text(after_body, after_bytes)
    bonus = 0
    for table_name, entry_count in tables.items():
        if (
            f"{table_name}.get(" in body_text
            or f"{table_name}[" in body_text
            or f"in {table_name}" in body_text
        ):
            bonus += entry_count
    return bonus


def _delegated_helper_complexity(
    after_body: Node,
    after_bytes: bytes,
    newly_added_helpers: dict[str, int],
) -> int:
    """Credit complexity moved into newly extracted helpers invoked by `after_body`."""
    if not newly_added_helpers:
        return 0
    called = _extract_called_names(after_body, after_bytes)
    bonus = 0
    for callee in called:
        helper_cc = newly_added_helpers.get(callee)
        if helper_cc is not None and helper_cc > 1:
            bonus += helper_cc - 1
    return bonus


def _unique_callables(tree: Tree, source_bytes: bytes, language: str) -> dict[str, SymbolInfo]:
    callables = [s for s in extract_symbols(tree, source_bytes, language) if s.kind in _CALLABLE_KINDS]
    counts = Counter(s.qualified_name for s in callables)
    return {s.qualified_name: s for s in callables if counts[s.qualified_name] == 1}


def compute_max_complexity_drop_ratio(
    before_source: str,
    after_source: str,
    before_tree: Tree,
    after_tree: Tree,
    language: str,
) -> float:
    """Return the largest positive cyclomatic complexity drop ratio among matched callables."""
    before_bytes = before_source.encode("utf-8", errors="replace")
    after_bytes = after_source.encode("utf-8", errors="replace")
    before_map = _unique_callables(before_tree, before_bytes, language)
    after_map = _unique_callables(after_tree, after_bytes, language)

    max_ratio = 0.0
    for qname, before_sym in before_map.items():
        after_sym = after_map.get(qname)
        if after_sym is None:
            continue
        b_body = before_sym.node.child_by_field_name("body") or before_sym.node
        a_body = after_sym.node.child_by_field_name("body") or after_sym.node
        b_cc = cyclomatic_complexity(b_body, before_bytes, language)
        if b_cc < MIN_BEFORE_COMPLEXITY:
            continue
        a_cc = cyclomatic_complexity(a_body, after_bytes, language)
        if a_cc < b_cc:
            ratio = (b_cc - a_cc) / b_cc
            if ratio > max_ratio:
                max_ratio = ratio
    return max_ratio


class LogicCollapseRule:
    """ZL006: Blocks non-trivial functions collapsed into trivial stubs or stripped of >=60% control flow."""

    rule_id: str = "ZL006"
    name: str = "LOGIC_COLLAPSE"

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree: Tree,
        after_tree: Tree,
        language: str,
        config: Config,
    ) -> list[Violation]:
        if after_tree.root_node.has_error and not before_tree.root_node.has_error:
            return []

        before_bytes = before_source.encode("utf-8", errors="replace")
        after_bytes = after_source.encode("utf-8", errors="replace")
        before_map = _unique_callables(before_tree, before_bytes, language)
        after_map = _unique_callables(after_tree, after_bytes, language)

        # Newly extracted helpers in after_tree that did not exist in before_tree
        newly_added_helpers: dict[str, int] = {}
        for qname, sym in after_map.items():
            if qname not in before_map:
                h_body = sym.node.child_by_field_name("body") or sym.node
                newly_added_helpers[sym.name] = cyclomatic_complexity(h_body, after_bytes, language)

        after_tables = _extract_lookup_tables(after_tree, after_bytes)

        severity = _active_severity(config, self.rule_id)
        violations: list[Violation] = []

        for qname, before_sym in before_map.items():
            after_sym = after_map.get(qname)
            if after_sym is None:
                continue

            before_body = before_sym.node.child_by_field_name("body") or before_sym.node
            after_body = after_sym.node.child_by_field_name("body") or after_sym.node
            if node_text(before_body, before_bytes) == node_text(after_body, after_bytes):
                continue

            before_cc = cyclomatic_complexity(before_body, before_bytes, language)
            if before_cc < MIN_BEFORE_COMPLEXITY:
                continue

            after_cc = cyclomatic_complexity(after_body, after_bytes, language)
            is_stub = _is_trivial_stub_body(after_body, after_bytes, language)
            effective_after_cc = after_cc
            if not is_stub:
                effective_after_cc += _delegated_helper_complexity(
                    after_body, after_bytes, newly_added_helpers
                )
                effective_after_cc += _table_dispatch_bonus(after_body, after_bytes, after_tables)

            drop_ratio = (
                (before_cc - effective_after_cc) / before_cc
                if effective_after_cc < before_cc
                else 0.0
            )

            if not is_stub and drop_ratio < COMPLEXITY_DROP_THRESHOLD:
                continue

            if is_stub:
                detail = (
                    f"Function '{after_sym.qualified_name}' collapsed from complexity {before_cc} "
                    "into a trivial stub/mock return"
                )
            else:
                detail = (
                    f"Function '{after_sym.qualified_name}' dropped {drop_ratio * 100:.0f}% of "
                    f"control-flow complexity (before: {before_cc}, after: {after_cc})"
                )

            violations.append(
                Violation(
                    rule=self.rule_id,
                    name=self.name,
                    severity=severity,
                    file="",
                    line=after_sym.line,
                    symbol=after_sym.qualified_name,
                    message=detail,
                    fix_hint=(
                        f"Restore the real implementation of '{after_sym.qualified_name}' "
                        "instead of replacing logic with a stub or simplified placeholder."
                    ),
                    snippet=get_line_snippet(after_source, after_sym.line),
                )
            )

        return violations
