# block_deleted.py — Python 3.11+, ZeroLemma Gate. ZL010 block-level control-flow collateral deletion rule.

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

from zerolemma.block_diff import (
    FunctionBlockDiff,
    LogicalBlock,
    diff_function_blocks,
    extract_logical_blocks,
)
from zerolemma.parser import SymbolInfo, extract_call_sites, extract_symbols, get_line_snippet, node_text
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Tree

    from zerolemma.config import Config

_CALLABLE_KINDS: frozenset[str] = frozenset({"function", "method", "constructor"})


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def _unique_callables(symbols: list[SymbolInfo]) -> dict[str, SymbolInfo]:
    callables = [s for s in symbols if s.kind in _CALLABLE_KINDS]
    counts = Counter(s.qualified_name for s in callables)
    return {s.qualified_name: s for s in callables if counts[s.qualified_name] == 1}


def analyze_block_diffs(
    before_source: str,
    after_source: str,
    before_bytes: bytes,
    after_bytes: bytes,
    before_symbols: list[SymbolInfo],
    after_symbols: list[SymbolInfo],
    language: str,
    config: Config,
    *,
    renamed_pairs: list[tuple[SymbolInfo, SymbolInfo]] | None = None,
) -> tuple[list[Violation], list[dict[str, Any]], list[dict[str, Any]]]:
    """Run block-level diffing across all matched callables and emit ZL010 on collateral deletions."""
    before_map = _unique_callables(before_symbols)
    after_map = _unique_callables(after_symbols)

    pairs: list[tuple[SymbolInfo, SymbolInfo]] = []
    for qname, before_sym in before_map.items():
        after_sym = after_map.get(qname)
        if after_sym is not None:
            pairs.append((before_sym, after_sym))
    if renamed_pairs:
        pairs.extend(renamed_pairs)

    severity = _active_severity(config, "ZL010")
    emit_zl010 = config.is_rule_enabled("ZL010")
    violations: list[Violation] = []
    edited_blocks: list[dict[str, Any]] = []
    deleted_blocks: list[dict[str, Any]] = []

    # Pre-extract blocks of newly added helper functions in after_symbols for extract-helper recognition
    newly_added_helper_blocks: dict[str, list[LogicalBlock]] = {}
    for qname, sym in after_map.items():
        if qname not in before_map:
            newly_added_helper_blocks[sym.name] = extract_logical_blocks(sym.node, after_bytes, language)

    for before_sym, after_sym in pairs:
        if node_text(before_sym.node, before_bytes) == node_text(after_sym.node, after_bytes):
            continue

        # Gather logical blocks from any newly added helpers called inside after_sym
        extracted_blocks: list[LogicalBlock] = []
        if newly_added_helper_blocks:
            body_txt = node_text(after_sym.node, after_bytes)
            for h_name, h_blocks in newly_added_helper_blocks.items():
                if f"{h_name}(" in body_txt:
                    extracted_blocks.extend(h_blocks)

        bdiff: FunctionBlockDiff = diff_function_blocks(
            after_sym.qualified_name,
            before_sym.node,
            after_sym.node,
            before_bytes,
            after_bytes,
            language,
            extracted_helper_blocks=extracted_blocks,
        )

        for item in bdiff.items:
            if item.status in ("MODIFIED", "ADDED") and item.after_block is not None:
                edited_blocks.append(item.after_block.to_dict(after_sym.qualified_name, item.status))

        for deleted in bdiff.collateral_deletions:
            deleted_blocks.append(deleted.to_dict(after_sym.qualified_name, "SILENTLY_DELETED"))
            if not emit_zl010:
                continue
            calls_note = (
                f" (used to call: {', '.join(deleted.calls_made)})"
                if deleted.calls_made
                else ""
            )
            violations.append(
                Violation(
                    rule="ZL010",
                    name="BLOCK_DELETED",
                    severity=severity,
                    file="",
                    line=deleted.line,
                    symbol=after_sym.qualified_name,
                    message=(
                        f"Collateral {deleted.block_type} block deleted at line {deleted.line} "
                        f"inside '{after_sym.qualified_name}'{calls_note}"
                    ),
                    fix_hint=(
                        f"Restore the deleted {deleted.block_type} block in '{after_sym.qualified_name}' "
                        "or confirm its removal was intentional."
                    ),
                    snippet=deleted.snippet or get_line_snippet(before_source, deleted.line),
                )
            )

    return violations, edited_blocks, deleted_blocks


class BlockDeletedRule:
    """ZL010: Detects collateral deletion of unrelated sibling logical blocks inside surviving functions."""

    rule_id: str = "ZL010"
    name: str = "BLOCK_DELETED"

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
        before_symbols = extract_symbols(before_tree, before_bytes, language)
        after_symbols = extract_symbols(after_tree, after_bytes, language)
        violations, _, _ = analyze_block_diffs(
            before_source,
            after_source,
            before_bytes,
            after_bytes,
            before_symbols,
            after_symbols,
            language,
            config,
        )
        return violations
