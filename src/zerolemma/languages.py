# languages.py — Python 3.11+, ZeroLemma Gate. Data-driven multi-language Tree-sitter LanguageSpec registry.

from __future__ import annotations

import importlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from tree_sitter import Language

from zerolemma.language_catalog import (
    LANGUAGE_CATALOG,
    detect_catalog_language,
    resolve_language_name,
)


@dataclass(frozen=True, slots=True)
class LanguageSpec:
    """Declarative AST grammar specification for a supported programming language."""

    name: str
    extensions: tuple[str, ...]
    scope_sep: str
    loader_module: str
    loader_attr: str
    comment_nodes: frozenset[str]
    function_nodes: frozenset[str]
    class_nodes: frozenset[str]
    namespace_nodes: frozenset[str]
    call_nodes: frozenset[str]
    block_nodes: frozenset[str]
    return_nodes: frozenset[str]
    import_nodes: frozenset[str]
    decorator_nodes: frozenset[str]


LANGUAGE_SPECS: dict[str, LanguageSpec] = {
    "python": LanguageSpec(
        name="python",
        extensions=(".py", ".pyi"),
        scope_sep=".",
        loader_module="tree_sitter_python",
        loader_attr="language",
        comment_nodes=frozenset({"comment"}),
        function_nodes=frozenset({"function_definition"}),
        class_nodes=frozenset({"class_definition"}),
        namespace_nodes=frozenset(),
        call_nodes=frozenset({"call"}),
        block_nodes=frozenset(
            {"if_statement", "elif_clause", "else_clause", "for_statement", "while_statement", "match_statement", "try_statement", "except_clause", "finally_clause", "with_statement"}
        ),
        return_nodes=frozenset({"return_statement", "raise_statement"}),
        import_nodes=frozenset({"import_statement", "import_from_statement"}),
        decorator_nodes=frozenset({"decorator"}),
    ),
    "javascript": LanguageSpec(
        name="javascript",
        extensions=(".js", ".mjs", ".cjs", ".jsx"),
        scope_sep=".",
        loader_module="tree_sitter_javascript",
        loader_attr="language",
        comment_nodes=frozenset({"comment"}),
        function_nodes=frozenset({"function_declaration", "generator_function_declaration", "method_definition", "arrow_function", "function_expression"}),
        class_nodes=frozenset({"class_declaration"}),
        namespace_nodes=frozenset(),
        call_nodes=frozenset({"call_expression"}),
        block_nodes=frozenset(
            {"if_statement", "else_clause", "for_statement", "for_in_statement", "while_statement", "do_statement", "switch_statement", "try_statement", "catch_clause", "finally_clause"}
        ),
        return_nodes=frozenset({"return_statement", "throw_statement"}),
        import_nodes=frozenset({"import_statement"}),
        decorator_nodes=frozenset({"decorator"}),
    ),
    "typescript": LanguageSpec(
        name="typescript",
        extensions=(".ts", ".mts", ".cts"),
        scope_sep=".",
        loader_module="tree_sitter_typescript",
        loader_attr="language_typescript",
        comment_nodes=frozenset({"comment"}),
        function_nodes=frozenset({"function_declaration", "generator_function_declaration", "method_definition", "arrow_function", "function_expression"}),
        class_nodes=frozenset({"class_declaration", "abstract_class_declaration"}),
        namespace_nodes=frozenset(),
        call_nodes=frozenset({"call_expression"}),
        block_nodes=frozenset(
            {"if_statement", "else_clause", "for_statement", "for_in_statement", "while_statement", "do_statement", "switch_statement", "try_statement", "catch_clause", "finally_clause"}
        ),
        return_nodes=frozenset({"return_statement", "throw_statement"}),
        import_nodes=frozenset({"import_statement"}),
        decorator_nodes=frozenset({"decorator"}),
    ),
    "tsx": LanguageSpec(
        name="tsx",
        extensions=(".tsx",),
        scope_sep=".",
        loader_module="tree_sitter_typescript",
        loader_attr="language_tsx",
        comment_nodes=frozenset({"comment"}),
        function_nodes=frozenset({"function_declaration", "generator_function_declaration", "method_definition", "arrow_function", "function_expression"}),
        class_nodes=frozenset({"class_declaration", "abstract_class_declaration"}),
        namespace_nodes=frozenset(),
        call_nodes=frozenset({"call_expression"}),
        block_nodes=frozenset(
            {"if_statement", "else_clause", "for_statement", "for_in_statement", "while_statement", "do_statement", "switch_statement", "try_statement", "catch_clause", "finally_clause"}
        ),
        return_nodes=frozenset({"return_statement", "throw_statement"}),
        import_nodes=frozenset({"import_statement"}),
        decorator_nodes=frozenset({"decorator"}),
    ),
    "cpp": LanguageSpec(
        name="cpp",
        extensions=(".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx"),
        scope_sep="::",
        loader_module="tree_sitter_cpp",
        loader_attr="language",
        comment_nodes=frozenset({"comment"}),
        function_nodes=frozenset({"function_definition"}),
        class_nodes=frozenset({"class_specifier", "struct_specifier"}),
        namespace_nodes=frozenset({"namespace_definition"}),
        call_nodes=frozenset({"call_expression"}),
        block_nodes=frozenset(
            {"if_statement", "else_clause", "for_statement", "for_range_loop", "while_statement", "do_statement", "switch_statement", "try_statement", "catch_clause"}
        ),
        return_nodes=frozenset({"return_statement", "throw_statement"}),
        import_nodes=frozenset({"preproc_include"}),
        decorator_nodes=frozenset({"attribute_declaration"}),
    ),
    "csharp": LanguageSpec(
        name="csharp",
        extensions=(".cs",),
        scope_sep=".",
        loader_module="tree_sitter_c_sharp",
        loader_attr="language",
        comment_nodes=frozenset({"comment"}),
        function_nodes=frozenset({"method_declaration", "constructor_declaration"}),
        class_nodes=frozenset({"class_declaration", "struct_declaration", "record_declaration"}),
        namespace_nodes=frozenset({"namespace_declaration", "file_scoped_namespace_declaration"}),
        call_nodes=frozenset({"invocation_expression"}),
        block_nodes=frozenset(
            {"if_statement", "for_statement", "foreach_statement", "while_statement", "do_statement", "switch_statement", "try_statement", "catch_clause", "finally_clause", "using_statement"}
        ),
        return_nodes=frozenset({"return_statement", "throw_statement"}),
        import_nodes=frozenset({"using_directive"}),
        decorator_nodes=frozenset({"attribute_list"}),
    ),
    "go": LanguageSpec(
        name="go",
        extensions=(".go",),
        scope_sep=".",
        loader_module="tree_sitter_go",
        loader_attr="language",
        comment_nodes=frozenset({"comment"}),
        function_nodes=frozenset({"function_declaration", "method_declaration"}),
        class_nodes=frozenset({"type_spec"}),
        namespace_nodes=frozenset(),
        call_nodes=frozenset({"call_expression"}),
        block_nodes=frozenset(
            {"if_statement", "for_statement", "expression_switch_statement", "type_switch_statement", "select_statement", "defer_statement"}
        ),
        return_nodes=frozenset({"return_statement"}),
        import_nodes=frozenset({"import_declaration"}),
        decorator_nodes=frozenset(),
    ),
    "rust": LanguageSpec(
        name="rust",
        extensions=(".rs",),
        scope_sep="::",
        loader_module="tree_sitter_rust",
        loader_attr="language",
        comment_nodes=frozenset({"line_comment", "block_comment"}),
        function_nodes=frozenset({"function_item"}),
        class_nodes=frozenset({"struct_item", "enum_item", "trait_item"}),
        namespace_nodes=frozenset({"mod_item"}),
        call_nodes=frozenset({"call_expression"}),
        block_nodes=frozenset(
            {"if_expression", "for_expression", "while_expression", "loop_expression", "match_expression"}
        ),
        return_nodes=frozenset({"return_expression"}),
        import_nodes=frozenset({"use_declaration"}),
        decorator_nodes=frozenset({"attribute_item"}),
    ),
}

SUPPORTED_LANGUAGES: tuple[str, ...] = tuple(LANGUAGE_SPECS.keys())

EXTENSION_MAP: dict[str, str] = {
    ext: spec.name
    for spec in LANGUAGE_SPECS.values()
    for ext in spec.extensions
}

ALL_COMMENT_NODE_TYPES: frozenset[str] = frozenset().union(
    *(spec.comment_nodes for spec in LANGUAGE_SPECS.values())
)


def get_spec(language: str) -> LanguageSpec:
    """Return the LanguageSpec for `language`, raising ValueError if unknown."""
    spec = LANGUAGE_SPECS.get(language)
    if spec is None:
        raise ValueError(f"Unsupported language: {language!r}")
    return spec


@lru_cache(maxsize=len(LANGUAGE_SPECS))
def _try_load_language(language: str) -> Language | None:
    spec = LANGUAGE_SPECS.get(language)
    if spec is None:
        return None
    try:
        mod = importlib.import_module(spec.loader_module)
        factory = getattr(mod, spec.loader_attr)
        return Language(factory())
    except (ImportError, AttributeError, OSError):
        return None


def is_language_available(language: str) -> bool:
    """Return True if the Tree-sitter grammar package for `language` is installed."""
    return _try_load_language(language) is not None


def available_languages() -> tuple[str, ...]:
    """Return all registered languages whose Tree-sitter grammar is currently installed."""
    return tuple(name for name in SUPPORTED_LANGUAGES if is_language_available(name))


def load_ts_language(language: str) -> Language:
    """Load and cache the Tree-sitter Language for `language`, raising ValueError if unavailable."""
    lang = _try_load_language(language)
    if lang is None:
        raise ValueError(f"Tree-sitter grammar not installed or unsupported for language: {language!r}")
    return lang


def is_native_ts_language(language: str) -> bool:
    """Return True if `language` uses a native compiled Tree-sitter grammar."""
    return is_language_available(language)


def language_parser_tier(language: str) -> Literal["tree-sitter", "structural"]:
    """Return whether `language` executes on native Tree-sitter AST or the universal structural engine."""
    resolved = resolve_language_name(language) or language
    return "tree-sitter" if is_native_ts_language(resolved) else "structural"


def total_supported_languages() -> int:
    """Return the total number of languages in ZeroLemma's catalog (250)."""
    return len(LANGUAGE_CATALOG)


def detect_language(path: Path | str) -> str | None:
    """Detect language ID from file extension/name (native Tree-sitter first, then 250-language catalog)."""
    suffix = Path(path).suffix.lower()
    native = EXTENSION_MAP.get(suffix)
    if native is not None and is_language_available(native):
        return native
    return detect_catalog_language(path, include_non_watch=False)


def detect_language_explicit(path: Path | str) -> str | None:
    """Detect language ID including opt-in markup/config formats for explicit two-file comparisons."""
    detected = detect_language(path)
    if detected is not None:
        return detected
    return detect_catalog_language(path, include_non_watch=True)
