# decorators.py — Python 3.11+, ZeroLemma Gate. ZL008 AST rule warning when decorators or attributes are stripped.

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from zerolemma.parser import SymbolInfo, extract_symbols, get_line_snippet, node_text
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Node, Tree

    from zerolemma.config import Config


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def _normalize_decorator(raw: str, prefix: str) -> str:
    text = " ".join(raw.split()).strip()
    if prefix == "@":
        inner = text.lstrip("@").strip()
        head = inner.split("(", 1)[0].strip()
        return f"@{head}" if head else text
    if prefix == "[":
        inner = text.strip("[] ").strip()
        head = inner.split("(", 1)[0].strip()
        return f"[{head}]" if head else text
    return text


def _extract_symbol_decorators(sym: SymbolInfo, source_bytes: bytes, language: str) -> list[str]:
    node = sym.node
    decorators: list[str] = []

    if language == "python":
        parent = node.parent
        if parent is not None and parent.type == "decorated_definition":
            for child in parent.children:
                if child.type == "decorator":
                    decorators.append(_normalize_decorator(node_text(child, source_bytes), "@"))
        return decorators

    if language in ("javascript", "typescript", "tsx"):
        # Class declarations contain decorator children directly.
        for child in node.children:
            if child.type == "decorator":
                decorators.append(_normalize_decorator(node_text(child, source_bytes), "@"))
        # Method definitions in class_body have immediately preceding sibling decorators.
        prev = node.prev_named_sibling
        sibling_decs: list[str] = []
        while prev is not None and prev.type == "decorator":
            sibling_decs.append(_normalize_decorator(node_text(prev, source_bytes), "@"))
            prev = prev.prev_named_sibling
        sibling_decs.reverse()
        decorators.extend(sibling_decs)
        return decorators

    if language == "csharp":
        for child in node.children:
            if child.type == "attribute_list":
                for sub in child.named_children:
                    if sub.type == "attribute":
                        decorators.append(_normalize_decorator(node_text(sub, source_bytes), "["))
        return decorators

    if language == "cpp":
        for child in node.children:
            if child.type == "attribute_declaration":
                decorators.append(" ".join(node_text(child, source_bytes).split()))
        return decorators

    return decorators


def _unique_symbols(tree: Tree, source_bytes: bytes, language: str) -> dict[str, SymbolInfo]:
    syms = extract_symbols(tree, source_bytes, language)
    counts = Counter(s.qualified_name for s in syms)
    return {s.qualified_name: s for s in syms if counts[s.qualified_name] == 1}


class DecoratorStrippedRule:
    """ZL008: Warns when existing decorators or attributes are removed from a surviving symbol."""

    rule_id: str = "ZL008"
    name: str = "DECORATOR_STRIPPED"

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
        before_map = _unique_symbols(before_tree, before_bytes, language)
        after_map = _unique_symbols(after_tree, after_bytes, language)

        severity = _active_severity(config, self.rule_id)
        violations: list[Violation] = []

        for qname, before_sym in before_map.items():
            after_sym = after_map.get(qname)
            if after_sym is None:
                continue

            before_decs = Counter(_extract_symbol_decorators(before_sym, before_bytes, language))
            if not before_decs:
                continue
            after_decs = Counter(_extract_symbol_decorators(after_sym, after_bytes, language))

            removed: list[str] = []
            for dec, count in before_decs.items():
                deficit = count - after_decs[dec]
                if deficit > 0:
                    removed.append(dec)

            if not removed:
                continue

            removed_list = ", ".join(removed)
            violations.append(
                Violation(
                    rule=self.rule_id,
                    name=self.name,
                    severity=severity,
                    file="",
                    line=after_sym.line,
                    symbol=after_sym.qualified_name,
                    message=(
                        f"{after_sym.kind.capitalize()} '{after_sym.qualified_name}' "
                        f"lost decorator/attribute(s): {removed_list}"
                    ),
                    fix_hint=(
                        f"Restore the removed decorator/attribute(s) ({removed_list}) "
                        f"on '{after_sym.qualified_name}' unless the change is intentional."
                    ),
                    snippet=get_line_snippet(after_source, after_sym.line),
                )
            )

        return violations
