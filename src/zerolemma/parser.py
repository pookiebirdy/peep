# parser.py — Python 3.11+, ZeroLemma Gate. Tree-sitter parser, symbol/param extraction, call sites, and imports.

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from tree_sitter import Language, Node, Parser, Tree

from zerolemma.languages import (
    ALL_COMMENT_NODE_TYPES,
    EXTENSION_MAP,
    SUPPORTED_LANGUAGES,
    available_languages,
    detect_language,
    get_spec,
    is_language_available,
    load_ts_language,
)

SymbolKind = Literal["function", "method", "class", "struct", "record", "constructor", "enum", "trait", "interface"]
COMMENT_NODE_TYPES: frozenset[str] = ALL_COMMENT_NODE_TYPES


@dataclass(frozen=True, slots=True)
class SymbolInfo:
    """Top-level or class/struct/impl-level symbol extracted from a Tree-sitter AST."""

    name: str
    qualified_name: str
    kind: SymbolKind
    line: int
    end_line: int
    node: Node


@dataclass(frozen=True, slots=True)
class ParamSpec:
    """Callable parameter arity metadata (`max_args=None` indicates variadic)."""

    param_count: int
    min_args: int
    max_args: int | None


@dataclass(frozen=True, slots=True)
class CallSite:
    """Single function or method invocation extracted from an AST."""

    caller_symbol: str
    callee_name: str
    callee_leaf: str
    arg_count: int
    has_variadic: bool
    line: int


def get_language(language: str) -> Language:
    return load_ts_language(language)


def get_parser(language: str) -> Parser:
    return Parser(load_ts_language(language))


def parse_source(source: str | bytes, language: str) -> Tree:
    data = source.encode("utf-8", errors="replace") if isinstance(source, str) else source
    return get_parser(language).parse(data)


def node_text(node: Node, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def node_line(node: Node) -> int:
    return node.start_point[0] + 1


def node_end_line(node: Node) -> int:
    return node.end_point[0] + 1


def walk_nodes(root: Node) -> Iterator[Node]:
    stack: list[Node] = [root]
    while stack:
        current = stack.pop()
        yield current
        children = current.children
        for idx in range(len(children) - 1, -1, -1):
            stack.append(children[idx])


def get_line_snippet(source: str, line: int, max_len: int = 120) -> str:
    lines = source.splitlines()
    if line < 1 or line > len(lines):
        return ""
    text = lines[line - 1].strip()
    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def extract_comments(tree: Tree, source_bytes: bytes) -> list[tuple[int, str, Node]]:
    results: list[tuple[int, str, Node]] = []
    for node in walk_nodes(tree.root_node):
        if node.type in COMMENT_NODE_TYPES:
            results.append((node_line(node), node_text(node, source_bytes), node))
    return results


def _cpp_extract_func_name(fn_node: Node, source_bytes: bytes) -> str | None:
    decl = fn_node.child_by_field_name("declarator")
    depth = 0
    while decl is not None and depth < 16:
        depth += 1
        if decl.type == "function_declarator":
            inner = decl.child_by_field_name("declarator")
            return node_text(inner, source_bytes).strip() if inner is not None else None
        if decl.type in ("pointer_declarator", "reference_declarator", "parenthesized_declarator"):
            decl = decl.child_by_field_name("declarator")
            continue
        break
    return None


def _cpp_find_param_list(fn_node: Node) -> Node | None:
    decl = fn_node.child_by_field_name("declarator")
    depth = 0
    while decl is not None and depth < 16:
        depth += 1
        if decl.type == "function_declarator":
            return decl.child_by_field_name("parameters")
        if decl.type in ("pointer_declarator", "reference_declarator", "parenthesized_declarator"):
            decl = decl.child_by_field_name("declarator")
            continue
        break
    return None


def _go_extract_receiver_type(method_node: Node, source_bytes: bytes) -> str | None:
    recv = method_node.child_by_field_name("receiver")
    if recv is None:
        return None
    text = node_text(recv, source_bytes)
    idents = re.findall(r"[A-Za-z_]\w*", text)
    return idents[-1] if idents else None


def _rust_extract_impl_type(impl_node: Node, source_bytes: bytes) -> str | None:
    type_node = impl_node.child_by_field_name("type")
    if type_node is None:
        return None
    raw = node_text(type_node, source_bytes).strip()
    head = raw.split("<", 1)[0].strip()
    return head.split("::")[-1] if head else None


def _join_scope(scope: tuple[str, ...], name: str, sep: str) -> str:
    return sep.join((*scope, name)) if scope else name


def extract_symbols(tree: Tree, source_bytes: bytes, language: str) -> list[SymbolInfo]:
    """Extract top-level and class/struct/impl-level symbols across all 7 supported languages."""
    symbols: list[SymbolInfo] = []
    sep = get_spec(language).scope_sep
    stack: list[tuple[Node, tuple[str, ...], bool]] = [(tree.root_node, (), False)]

    while stack:
        node, scope, in_type = stack.pop()
        ntype = node.type

        if language == "python":
            if ntype == "class_definition":
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    symbols.append(SymbolInfo(name, qname, "class", node_line(node), node_end_line(node), node))
                    body = node.child_by_field_name("body")
                    if body is not None:
                        stack.append((body, (*scope, name), True))
                continue
            if ntype == "function_definition":
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    kind: SymbolKind = "method" if in_type else "function"
                    symbols.append(SymbolInfo(name, qname, kind, node_line(node), node_end_line(node), node))
                continue

        elif language in ("javascript", "typescript", "tsx"):
            if ntype in ("class_declaration", "abstract_class_declaration"):
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    symbols.append(SymbolInfo(name, qname, "class", node_line(node), node_end_line(node), node))
                    body = node.child_by_field_name("body")
                    if body is not None:
                        stack.append((body, (*scope, name), True))
                continue
            if ntype in ("function_declaration", "generator_function_declaration"):
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    symbols.append(SymbolInfo(name, qname, "function", node_line(node), node_end_line(node), node))
                continue
            if ntype == "method_definition" and in_type:
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    kind = "constructor" if name == "constructor" else "method"
                    symbols.append(SymbolInfo(name, qname, kind, node_line(node), node_end_line(node), node))
                continue
            if ntype in ("public_field_definition", "field_definition") and in_type:
                name_node = node.child_by_field_name("name")
                val_node = node.child_by_field_name("value")
                if name_node is not None and val_node is not None and val_node.type in ("arrow_function", "function_expression"):
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    symbols.append(SymbolInfo(name, qname, "method", node_line(node), node_end_line(node), val_node))
                continue
            if ntype == "variable_declarator" and not in_type:
                name_node = node.child_by_field_name("name")
                val_node = node.child_by_field_name("value")
                if name_node is not None and val_node is not None and val_node.type in ("arrow_function", "function_expression"):
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    symbols.append(SymbolInfo(name, qname, "function", node_line(node), node_end_line(node), val_node))
                continue

        elif language == "cpp":
            if ntype == "namespace_definition":
                name_node = node.child_by_field_name("name")
                ns_scope = (*scope, node_text(name_node, source_bytes)) if name_node is not None else scope
                body = node.child_by_field_name("body")
                if body is not None:
                    stack.append((body, ns_scope, False))
                continue
            if ntype in ("class_specifier", "struct_specifier"):
                body = node.child_by_field_name("body")
                name_node = node.child_by_field_name("name")
                if body is not None and name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    kind = "struct" if ntype == "struct_specifier" else "class"
                    symbols.append(SymbolInfo(name, qname, kind, node_line(node), node_end_line(node), node))
                    stack.append((body, (*scope, name), True))
                continue
            if ntype == "function_definition":
                raw_name = _cpp_extract_func_name(node, source_bytes)
                if raw_name:
                    leaf = raw_name.split("::")[-1]
                    qname = _join_scope(scope, raw_name, sep)
                    kind = "method" if (in_type or "::" in raw_name) else "function"
                    symbols.append(SymbolInfo(leaf, qname, kind, node_line(node), node_end_line(node), node))
                continue

        elif language == "csharp":
            if ntype in ("namespace_declaration", "file_scoped_namespace_declaration"):
                name_node = node.child_by_field_name("name")
                ns_scope = (*scope, node_text(name_node, source_bytes)) if name_node is not None else scope
                children = node.children
                for idx in range(len(children) - 1, -1, -1):
                    if children[idx] is not name_node:
                        stack.append((children[idx], ns_scope, False))
                continue
            if ntype in ("class_declaration", "struct_declaration", "record_declaration"):
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    kind = "struct" if ntype == "struct_declaration" else ("record" if ntype == "record_declaration" else "class")
                    symbols.append(SymbolInfo(name, qname, kind, node_line(node), node_end_line(node), node))
                    body = node.child_by_field_name("body")
                    if body is not None:
                        stack.append((body, (*scope, name), True))
                continue
            if ntype in ("method_declaration", "constructor_declaration"):
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    kind = "constructor" if ntype == "constructor_declaration" else "method"
                    symbols.append(SymbolInfo(name, qname, kind, node_line(node), node_end_line(node), node))
                continue

        elif language == "go":
            if ntype == "type_spec":
                name_node = node.child_by_field_name("name")
                type_node = node.child_by_field_name("type")
                if name_node is not None and type_node is not None:
                    if type_node.type in ("struct_type", "interface_type"):
                        name = node_text(name_node, source_bytes)
                        kind = "interface" if type_node.type == "interface_type" else "struct"
                        symbols.append(SymbolInfo(name, name, kind, node_line(node), node_end_line(node), node))
                continue
            if ntype == "method_declaration":
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    recv = _go_extract_receiver_type(node, source_bytes)
                    qname = f"{recv}.{name}" if recv else name
                    symbols.append(SymbolInfo(name, qname, "method", node_line(node), node_end_line(node), node))
                continue
            if ntype == "function_declaration":
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    symbols.append(SymbolInfo(name, name, "function", node_line(node), node_end_line(node), node))
                continue

        elif language == "rust":
            if ntype == "mod_item":
                name_node = node.child_by_field_name("name")
                body = node.child_by_field_name("body")
                if name_node is not None and body is not None:
                    stack.append((body, (*scope, node_text(name_node, source_bytes)), False))
                continue
            if ntype in ("struct_item", "enum_item", "trait_item"):
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    kind = "struct" if ntype == "struct_item" else ("enum" if ntype == "enum_item" else "trait")
                    symbols.append(SymbolInfo(name, qname, kind, node_line(node), node_end_line(node), node))
                continue
            if ntype == "impl_item":
                impl_type = _rust_extract_impl_type(node, source_bytes)
                body = node.child_by_field_name("body")
                if body is not None:
                    next_scope = (*scope, impl_type) if impl_type else scope
                    stack.append((body, next_scope, True))
                continue
            if ntype == "function_item":
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    name = node_text(name_node, source_bytes)
                    qname = _join_scope(scope, name, sep)
                    kind = "method" if in_type else "function"
                    symbols.append(SymbolInfo(name, qname, kind, node_line(node), node_end_line(node), node))
                continue

        children = node.children
        for idx in range(len(children) - 1, -1, -1):
            stack.append((children[idx], scope, in_type))

    return symbols


def extract_symbol_params(sym: SymbolInfo, source_bytes: bytes, language: str) -> ParamSpec:
    """Compute `(param_count, min_args, max_args)` for a callable symbol."""
    if sym.kind not in ("function", "method", "constructor"):
        return ParamSpec(0, 0, 0)

    node = sym.node
    params_node: Node | None = None
    if language == "cpp":
        params_node = _cpp_find_param_list(node)
    else:
        params_node = node.child_by_field_name("parameters")

    if params_node is None:
        return ParamSpec(0, 0, 0)

    total = 0
    required = 0
    variadic = False

    if language == "python":
        named = [c for c in params_node.named_children if c.type not in COMMENT_NODE_TYPES]
        for idx, child in enumerate(named):
            ctype = child.type
            if ctype in ("positional_separator", "keyword_separator"):
                continue
            if ctype in ("list_splat_pattern", "dictionary_splat_pattern"):
                variadic = True
                continue
            raw_txt = node_text(child, source_bytes).strip()
            if idx == 0 and sym.kind == "method" and raw_txt.split(":", 1)[0].strip() in ("self", "cls"):
                continue
            total += 1
            if ctype in ("default_parameter", "typed_default_parameter"):
                continue
            required += 1
        return ParamSpec(total, required, None if variadic else total)

    if language in ("javascript", "typescript", "tsx"):
        for child in params_node.named_children:
            ctype = child.type
            if ctype in COMMENT_NODE_TYPES:
                continue
            raw = node_text(child, source_bytes).strip()
            if ctype == "rest_pattern" or raw.startswith("..."):
                variadic = True
                continue
            if ctype == "required_parameter" and raw.startswith("this"):
                continue
            total += 1
            if ctype in ("optional_parameter", "assignment_pattern"):
                continue
            if child.child_by_field_name("value") is not None or "?" in raw.split(":", 1)[0]:
                continue
            required += 1
        return ParamSpec(total, required, None if variadic else total)

    if language == "cpp":
        for child in params_node.named_children:
            ctype = child.type
            if ctype in COMMENT_NODE_TYPES:
                continue
            raw = node_text(child, source_bytes).strip()
            if raw == "void":
                continue
            if ctype == "variadic_parameter_declaration" or "..." in raw:
                variadic = True
                continue
            total += 1
            if ctype == "optional_parameter_declaration" or "=" in raw:
                continue
            required += 1
        return ParamSpec(total, required, None if variadic else total)

    if language == "csharp":
        for child in params_node.named_children:
            if child.type in COMMENT_NODE_TYPES:
                continue
            raw = node_text(child, source_bytes).strip()
            if raw.startswith("params ") or " params " in raw:
                variadic = True
                continue
            if raw.startswith("this "):
                # Extension method receiver
                continue
            total += 1
            if "=" in raw:
                continue
            required += 1
        return ParamSpec(total, required, None if variadic else total)

    if language == "go":
        for child in params_node.named_children:
            if child.type in COMMENT_NODE_TYPES:
                continue
            if child.type == "variadic_parameter_declaration":
                variadic = True
                continue
            if child.type == "parameter_declaration":
                # Go supports `a, b int` grouped parameters.
                idents = [c for c in child.named_children if c.type == "identifier"]
                n_params = max(1, len(idents))
                total += n_params
                required += n_params
        return ParamSpec(total, required, None if variadic else total)

    if language == "rust":
        for child in params_node.named_children:
            if child.type in COMMENT_NODE_TYPES or child.type == "self_parameter":
                continue
            if child.type == "variadic_parameter":
                variadic = True
                continue
            total += 1
            required += 1
        return ParamSpec(total, required, None if variadic else total)

    return ParamSpec(total, required, None if variadic else total)


def _enclosing_symbol_name(node: Node, symbols: list[SymbolInfo]) -> str:
    best = "<module>"
    best_span = 1 << 60
    start = node.start_byte
    end = node.end_byte
    for sym in symbols:
        if sym.node.start_byte <= start and end <= sym.node.end_byte:
            span = sym.node.end_byte - sym.node.start_byte
            if span < best_span:
                best_span = span
                best = sym.qualified_name
    return best


def _extract_call_args_info(call_node: Node, source_bytes: bytes, language: str) -> tuple[int, bool]:
    args_node = call_node.child_by_field_name("arguments")
    if args_node is None and language == "csharp":
        for child in call_node.children:
            if child.type == "argument_list":
                args_node = child
                break
    if args_node is None:
        return (0, False)

    count = 0
    has_variadic = False
    for child in args_node.named_children:
        ctype = child.type
        if ctype in COMMENT_NODE_TYPES:
            continue
        if ctype in ("list_splat", "dictionary_splat", "spread_element"):
            has_variadic = True
            continue
        if language == "go" and node_text(child, source_bytes).strip().endswith("..."):
            has_variadic = True
            continue
        count += 1
    return (count, has_variadic)


def _normalize_callee(raw_callee: str) -> tuple[str, str]:
    cleaned = " ".join(raw_callee.split()).strip()
    if not cleaned:
        return ("", "")
    # Strip template/generic suffixes for leaf matching
    parts = re.split(r"(?:\?\.|\.|::|->)", cleaned)
    leaf = parts[-1].split("<", 1)[0].strip() if parts else cleaned
    return (cleaned, leaf)


def extract_call_sites(
    tree: Tree,
    source_bytes: bytes,
    language: str,
    symbols: list[SymbolInfo] | None = None,
) -> list[CallSite]:
    """Extract all function and method call sites with caller scope and argument arity."""
    spec = get_spec(language)
    syms = symbols if symbols is not None else extract_symbols(tree, source_bytes, language)
    calls: list[CallSite] = []

    for node in walk_nodes(tree.root_node):
        if node.type not in spec.call_nodes:
            continue
        fn_node = node.child_by_field_name("function")
        if fn_node is None:
            continue
        raw = node_text(fn_node, source_bytes)
        callee_name, callee_leaf = _normalize_callee(raw)
        if not callee_leaf or not re.match(r"^[A-Za-z_]\w*$", callee_leaf):
            continue
        arg_count, has_variadic = _extract_call_args_info(node, source_bytes, language)
        caller = _enclosing_symbol_name(node, syms)
        calls.append(
            CallSite(
                caller_symbol=caller,
                callee_name=callee_name,
                callee_leaf=callee_leaf,
                arg_count=arg_count,
                has_variadic=has_variadic,
                line=node_line(node),
            )
        )
    return calls


def extract_imports(tree: Tree, source_bytes: bytes, language: str) -> list[str]:
    """Extract raw normalized import/include/use statements from a file AST."""
    spec = get_spec(language)
    if not spec.import_nodes:
        return []
    imports: list[str] = []
    for node in walk_nodes(tree.root_node):
        if node.type in spec.import_nodes:
            text = " ".join(node_text(node, source_bytes).split())
            if text:
                imports.append(text)
    return imports


__all__ = [
    "COMMENT_NODE_TYPES",
    "CallSite",
    "EXTENSION_MAP",
    "ParamSpec",
    "SUPPORTED_LANGUAGES",
    "SymbolInfo",
    "SymbolKind",
    "available_languages",
    "detect_language",
    "extract_call_sites",
    "extract_comments",
    "extract_imports",
    "extract_symbol_params",
    "extract_symbols",
    "get_language",
    "get_line_snippet",
    "get_parser",
    "is_language_available",
    "node_end_line",
    "node_line",
    "node_text",
    "parse_source",
    "walk_nodes",
]
