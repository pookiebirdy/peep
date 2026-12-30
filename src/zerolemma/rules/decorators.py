# decorators.py — Python 3.11+, ZeroLemma Gate. ZL008 AST rule warning when decorators or attributes are stripped.

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from zerolemma.parser import SymbolInfo, extract_symbols, get_line_snippet, node_line, node_text, walk_nodes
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


def _extract_csharp_field_attributes(tree: Tree, source_bytes: bytes) -> dict[str, tuple[int, list[str]]]:
    """Extract Unity/C# field attributes like [SerializeField], [Range], [Header], [SyncVar] by Class.field."""
    fields: dict[str, tuple[int, list[str]]] = {}
    for cls in walk_nodes(tree.root_node):
        if cls.type not in ("class_declaration", "struct_declaration", "record_declaration"):
            continue
        cls_name_node = cls.child_by_field_name("name")
        if cls_name_node is None:
            continue
        cls_name = node_text(cls_name_node, source_bytes).strip()
        body = cls.child_by_field_name("body")
        if body is None:
            continue
        for member in body.named_children:
            if member.type != "field_declaration":
                continue
            attrs: list[str] = []
            field_names: list[str] = []
            for child in member.named_children:
                if child.type == "attribute_list":
                    for sub in child.named_children:
                        if sub.type == "attribute":
                            attrs.append(_normalize_decorator(node_text(sub, source_bytes), "["))
                elif child.type == "variable_declaration":
                    for decl in child.named_children:
                        if decl.type == "variable_declarator":
                            id_node = decl.child_by_field_name("name")
                            if id_node is None:
                                for part in decl.named_children:
                                    if part.type == "identifier":
                                        id_node = part
                                        break
                            if id_node is not None:
                                field_names.append(node_text(id_node, source_bytes).strip())
            for fname in field_names:
                if fname:
                    fields[f"{cls_name}.{fname}"] = (node_line(member), attrs)
    return fields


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

        if language == "csharp":
            b_fields = _extract_csharp_field_attributes(before_tree, before_bytes)
            a_fields = _extract_csharp_field_attributes(after_tree, after_bytes)
            for fqname, (_b_line, b_attrs) in b_fields.items():
                if not b_attrs or fqname not in a_fields:
                    continue
                a_line, a_attrs = a_fields[fqname]
                b_cnt = Counter(b_attrs)
                a_cnt = Counter(a_attrs)
                removed_f = [attr for attr, cnt in b_cnt.items() if cnt - a_cnt[attr] > 0]
                if not removed_f:
                    continue
                removed_list = ", ".join(removed_f)
                violations.append(
                    Violation(
                        rule=self.rule_id,
                        name=self.name,
                        severity=severity,
                        file="",
                        line=a_line,
                        symbol=fqname,
                        message=f"Field '{fqname}' lost attribute(s): {removed_list}",
                        fix_hint=(
                            f"Restore the removed attribute(s) ({removed_list}) on '{fqname}' "
                            "so Unity Inspector / serialization bindings stay intact."
                        ),
                        snippet=get_line_snippet(after_source, a_line),
                    )
                )

        return violations
