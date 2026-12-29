# safety_guards.py — Python 3.11+, ZeroLemma Gate. ZL004 AST rule warning when defensive guards are stripped from functions.

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING

from zerolemma.parser import SymbolInfo, extract_symbols, get_line_snippet, node_text
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Node, Tree

    from zerolemma.config import Config

_CALLABLE_KINDS: frozenset[str] = frozenset({"function", "method", "constructor"})
_EXIT_NODE_TYPES: frozenset[str] = frozenset({"return_statement", "raise_statement", "throw_statement"})
_BLOCK_NODE_TYPES: frozenset[str] = frozenset({"block", "statement_block", "compound_statement"})

_ASSERT_CALLEES: frozenset[str] = frozenset(
    {
        "assert",
        "static_assert",
        "throwifnull",
        "throwifnullorempty",
        "throwifnullorwhitespace",
        "checknotnull",
    }
)

_GUARD_COND_RE = re.compile(
    r"(?:\bis\s+(?:not\s+)?(?:None|null)\b|"
    r"[!=]==?\s*(?:None|null|nullptr|undefined|NULL)\b|"
    r"\b(?:None|null|nullptr|undefined|NULL)\s*[!=]==?|"
    r"^\s*\(?\s*(?:not\s+|!\s*)[A-Za-z_]|"
    r"\blen\s*\([^)]*\)\s*(?:==|<=|<)\s*0\b|"
    r"\.(?:length|size|count)\s*(?:\(\s*\))?\s*(?:===?|<=|<)\s*0\b|"
    r"(?:<=|<)\s*0\b|\b0\s*(?:>=|>)|"
    r"\b(?:isinstance|typeof|IsNullOrEmpty|IsNullOrWhiteSpace)\b|"
    r"\.empty\s*\(\s*\))",
)

_TOKEN_RE = re.compile(r"[A-Za-z_]\w*|\d+")
_BOILERPLATE_TOKENS: frozenset[str] = frozenset(
    {
        "return", "if", "else", "elif", "for", "while", "var", "let", "const",
        "def", "function", "void", "int", "float", "bool", "str", "string",
        "public", "private", "protected", "static", "async", "await",
        "true", "false", "null", "none", "nullptr", "undefined",
    }
)


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def _callee_final_ident(call_node: Node, source_bytes: bytes) -> str:
    fn_node = call_node.child_by_field_name("function")
    if fn_node is None:
        return ""
    raw = node_text(fn_node, source_bytes).strip()
    parts = re.split(r"(?:\?\.|\.|::|->)", raw)
    return parts[-1].strip().lower() if parts else ""


def _is_assertion_node(node: Node, source_bytes: bytes, language: str) -> bool:
    if language == "python":
        return node.type == "assert_statement"
    if language == "cpp" and node.type == "static_assert_declaration":
        return True
    if node.type in ("call_expression", "invocation_expression"):
        return _callee_final_ident(node, source_bytes) in _ASSERT_CALLEES
    return False


def _consequence_exits(consequence: Node | None) -> bool:
    if consequence is None:
        return False
    if consequence.type in _EXIT_NODE_TYPES:
        return True
    if consequence.type in _BLOCK_NODE_TYPES:
        return any(child.type in _EXIT_NODE_TYPES for child in consequence.named_children)
    return False


_DISABLED_GUARD_RE = re.compile(
    r"^\s*\(?\s*(?:False|false|0)\s*(?:\)?\s*$|(?:\s+(?:and)\b|\s*&&))",
)


def _is_guard_if(node: Node, source_bytes: bytes) -> bool:
    if node.type != "if_statement":
        return False
    cond = node.child_by_field_name("condition")
    if cond is not None and _DISABLED_GUARD_RE.search(node_text(cond, source_bytes)):
        return False
    if not _consequence_exits(node.child_by_field_name("consequence")):
        return False
    if node.child_by_field_name("alternative") is None:
        return True
    if cond is None:
        return False
    return _GUARD_COND_RE.search(node_text(cond, source_bytes)) is not None


def _count_nullsafe_operators(body: Node, source_bytes: bytes, language: str) -> int:
    """Count optional-chaining (?.) and nullish-coalescing (??) null-safety guards."""
    if language not in ("javascript", "typescript", "tsx", "csharp"):
        return 0
    raw = node_text(body, source_bytes)
    return raw.count("?.") + raw.count("??")


def _count_guards_and_spans(body: Node, source_bytes: bytes, language: str) -> tuple[int, list[tuple[int, int]]]:
    count = 0
    spans: list[tuple[int, int]] = []
    stack: list[Node] = [body]
    while stack:
        node = stack.pop()
        if _is_assertion_node(node, source_bytes, language) or _is_guard_if(node, source_bytes):
            count += 1
            spans.append((node.start_byte, node.end_byte))
            continue
        children = node.children
        for idx in range(len(children) - 1, -1, -1):
            stack.append(children[idx])
    count += _count_nullsafe_operators(body, source_bytes, language)
    return count, spans


def _non_guard_tokens(body: Node, source_bytes: bytes, guard_spans: list[tuple[int, int]]) -> set[str]:
    start = body.start_byte
    end = body.end_byte
    ordered = sorted(guard_spans)
    pieces: list[bytes] = []
    cursor = start
    for g_start, g_end in ordered:
        if g_start > cursor:
            pieces.append(source_bytes[cursor:g_start])
        cursor = max(cursor, g_end)
    if cursor < end:
        pieces.append(source_bytes[cursor:end])
    text = b" ".join(pieces).decode("utf-8", errors="replace")
    all_toks = {tok.lower() for tok in _TOKEN_RE.findall(text)}
    filtered = all_toks - _BOILERPLATE_TOKENS
    return filtered if filtered else all_toks


def _core_body_preserved(before_toks: set[str], after_toks: set[str]) -> bool:
    if not before_toks:
        return True
    if not after_toks:
        return False
    overlap = len(before_toks & after_toks)
    jaccard = overlap / len(before_toks | after_toks)
    retained = overlap / len(before_toks)
    return jaccard >= 0.45 or retained >= 0.50


def _unique_callables(tree: Tree, source_bytes: bytes, language: str) -> dict[str, SymbolInfo]:
    callables = [s for s in extract_symbols(tree, source_bytes, language) if s.kind in _CALLABLE_KINDS]
    counts = Counter(s.qualified_name for s in callables)
    return {s.qualified_name: s for s in callables if counts[s.qualified_name] == 1}


class SafetyGuardsRule:
    """ZL004: Warns when defensive assertions or early-exit guard clauses are removed from a function."""

    rule_id: str = "ZL004"
    name: str = "SAFETY_STRIPPED"

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree: Tree,
        after_tree: Tree,
        language: str,
        config: Config,
    ) -> list[Violation]:
        # Avoid false guard-stripping warnings on mid-edit syntax-broken files.
        if after_tree.root_node.has_error and not before_tree.root_node.has_error:
            return []

        before_bytes = before_source.encode("utf-8", errors="replace")
        after_bytes = after_source.encode("utf-8", errors="replace")

        before_map = _unique_callables(before_tree, before_bytes, language)
        after_map = _unique_callables(after_tree, after_bytes, language)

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

            before_count, before_spans = _count_guards_and_spans(before_body, before_bytes, language)
            if before_count == 0:
                continue
            after_count, after_spans = _count_guards_and_spans(after_body, after_bytes, language)
            if before_count <= after_count:
                continue

            before_toks = _non_guard_tokens(before_body, before_bytes, before_spans)
            after_toks = _non_guard_tokens(after_body, after_bytes, after_spans)
            if not _core_body_preserved(before_toks, after_toks):
                continue

            lost = before_count - after_count
            label = before_sym.kind.capitalize()
            violations.append(
                Violation(
                    rule=self.rule_id,
                    name=self.name,
                    severity=severity,
                    file="",
                    line=after_sym.line,
                    symbol=after_sym.qualified_name,
                    message=(
                        f"{label} '{after_sym.qualified_name}' lost {lost} defensive guard(s) "
                        f"(before: {before_count}, after: {after_count})"
                    ),
                    fix_hint="Restore the removed assertions or early-exit validation guards before proceeding.",
                    snippet=get_line_snippet(after_source, after_sym.line),
                )
            )

        return violations
