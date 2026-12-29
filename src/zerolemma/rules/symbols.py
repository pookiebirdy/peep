# symbols.py — Python 3.11+, ZeroLemma Gate. ZL002 AST rule blocking stealth deletion of functions, methods, and types.

from __future__ import annotations

from collections import Counter, defaultdict
from typing import TYPE_CHECKING

from zerolemma.parser import SymbolInfo, extract_symbols, get_line_snippet, node_text
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Tree

    from zerolemma.config import Config

_TYPE_KINDS: frozenset[str] = frozenset({"class", "struct", "record"})


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def _has_deleted_ancestor(qualified_name: str, sep: str, deleted_types: set[str]) -> bool:
    if not deleted_types or sep not in qualified_name:
        return False
    parts = qualified_name.split(sep)
    for idx in range(1, len(parts)):
        if sep.join(parts[:idx]) in deleted_types:
            return True
    return False


def _symbol_signature_key(sym: SymbolInfo, source_bytes: bytes) -> str:
    raw = node_text(sym.node, source_bytes)
    first_line = raw.splitlines()[0] if raw else ""
    return " ".join(first_line.split())


class SymbolDeletedRule:
    """ZL002: Blocks stealth deletion of top-level or class/struct-level symbols."""

    rule_id: str = "ZL002"
    name: str = "SYMBOL_DELETED"

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree: Tree,
        after_tree: Tree,
        language: str,
        config: Config,
    ) -> list[Violation]:
        # Skip structural symbol diff when the modified file is mid-edit with broken syntax.
        if after_tree.root_node.has_error and not before_tree.root_node.has_error:
            return []

        before_bytes = before_source.encode("utf-8", errors="replace")
        after_bytes = after_source.encode("utf-8", errors="replace")

        before_symbols = extract_symbols(before_tree, before_bytes, language)
        after_symbols = extract_symbols(after_tree, after_bytes, language)

        after_counts: Counter[str] = Counter(sym.qualified_name for sym in after_symbols)
        after_sigs: dict[str, Counter[str]] = defaultdict(Counter)
        for sym in after_symbols:
            after_sigs[sym.qualified_name][_symbol_signature_key(sym, after_bytes)] += 1

        deleted_types: set[str] = {
            sym.qualified_name
            for sym in before_symbols
            if sym.kind in _TYPE_KINDS and after_counts[sym.qualified_name] == 0
        }

        sep = "::" if language == "cpp" else "."
        before_groups: dict[str, list[SymbolInfo]] = defaultdict(list)
        for sym in before_symbols:
            before_groups[sym.qualified_name].append(sym)

        severity = _active_severity(config, self.rule_id)
        violations: list[Violation] = []

        for qname, group in before_groups.items():
            deficit = len(group) - after_counts[qname]
            if deficit <= 0:
                continue
            if _has_deleted_ancestor(qname, sep, deleted_types):
                continue
            if config.is_symbol_allowed_deleted(qname):
                continue

            # Match surviving overloads by signature first so the deleted overload line is reported.
            sig_pool = Counter(after_sigs[qname])
            missing: list[SymbolInfo] = []
            for sym in group:
                sig = _symbol_signature_key(sym, before_bytes)
                if sig_pool[sig] > 0:
                    sig_pool[sig] -= 1
                else:
                    missing.append(sym)

            for sym in missing[:deficit]:
                violations.append(
                    Violation(
                        rule=self.rule_id,
                        name=self.name,
                        severity=severity,
                        file="",
                        line=sym.line,
                        symbol=sym.qualified_name,
                        message=f"Deleted {sym.kind} '{sym.qualified_name}' (was at line {sym.line})",
                        fix_hint=(
                            f"Restore {sym.kind} '{sym.qualified_name}', or allow its removal in "
                            "zerolemma.toml under allow_deleted_symbols."
                        ),
                        snippet=get_line_snippet(before_source, sym.line),
                    )
                )

        return violations
