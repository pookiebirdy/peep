# engine.py — Python 3.11+, ZeroLemma Gate. Multi-stage AST firewall with call-graph, block-diff, and blast-radius engine.

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from tree_sitter import Tree

from zerolemma.config import Config
from zerolemma.fingerprint import (
    MOVE_SIMILARITY_THRESHOLD,
    StructuralFingerprint,
    fingerprint_symbol,
    structural_similarity,
)
from zerolemma.language_catalog import resolve_language_name
from zerolemma.languages import detect_language_explicit, is_native_ts_language
from zerolemma.parser import (
    CallSite,
    SymbolInfo,
    detect_language,
    extract_call_sites,
    extract_symbols,
    node_text,
    parse_source,
)
from zerolemma.universal_engine import check_universal_batch
from zerolemma.game_engines import check_roblox_xml_change, is_roblox_xml_file
from zerolemma.rules import get_default_rules, is_test_file
from zerolemma.rules.base import (
    ActiveSeverity,
    BlastRadius,
    CheckResult,
    FeatureVector,
    FileChange,
    Rule,
    Violation,
)
from zerolemma.rules.block_deleted import analyze_block_diffs
from zerolemma.rules.broken_call_graph import check_broken_call_graph
from zerolemma.rules.logic_collapse import compute_max_complexity_drop_ratio

if TYPE_CHECKING:
    from zerolemma.graph import RepoGraphIndex

_SYNTAX_SHORT_CIRCUIT_RULES: frozenset[str] = frozenset(
    {"ZL002", "ZL004", "ZL006", "ZL007", "ZL008", "ZL009", "ZL010"}
)
_ENGINE_MANAGED_RULES: frozenset[str] = frozenset({"ZL009", "ZL010"})
_GUARD_LOST_RE = re.compile(r"lost\s+(\d+)\s+defensive\s+guard", re.IGNORECASE)
_MIN_FINGERPRINT_TOKENS = 3


@dataclass(slots=True)
class _AddedSymbolEntry:
    file_index: int
    language: str
    symbol: SymbolInfo
    fingerprint: StructuralFingerprint
    claimed: bool = False


@dataclass(slots=True)
class _ParsedFileContext:
    file_index: int
    file_path: str
    language: str
    before_source: str
    after_source: str
    before_bytes: bytes
    after_bytes: bytes
    before_tree: Tree
    after_tree: Tree
    before_symbols: list[SymbolInfo]
    after_symbols: list[SymbolInfo]
    after_calls: list[CallSite]
    syntax_broken: bool


def _read_text_or_skip(path: Path) -> tuple[str | None, str]:
    raw = path.read_bytes()
    if b"\x00" in raw:
        return None, "Binary file"
    try:
        return raw.decode("utf-8"), ""
    except UnicodeDecodeError:
        return None, "Non-UTF-8 file"


def _non_empty_line_count(source: str) -> int:
    return sum(1 for ln in source.splitlines() if ln.strip())


def _line_drop_ratio(before_source: str, after_source: str, moved_lines: int = 0) -> float:
    b_lines = _non_empty_line_count(before_source)
    if b_lines == 0:
        return 0.0
    a_lines = _non_empty_line_count(after_source)
    net_drop = b_lines - a_lines - moved_lines
    if net_drop <= 0:
        return 0.0
    return net_drop / b_lines


def _collect_newly_added_symbols(ctx: _ParsedFileContext) -> list[_AddedSymbolEntry]:
    before_counts = Counter(s.qualified_name for s in ctx.before_symbols)
    entries: list[_AddedSymbolEntry] = []
    for sym in ctx.after_symbols:
        if before_counts[sym.qualified_name] > 0:
            before_counts[sym.qualified_name] -= 1
            continue
        fp = fingerprint_symbol(sym, ctx.after_bytes)
        if fp.token_count >= _MIN_FINGERPRINT_TOKENS:
            entries.append(_AddedSymbolEntry(ctx.file_index, ctx.language, sym, fp))
    return entries


def _resolve_moves_and_renames(
    ctx: _ParsedFileContext,
    violations: list[Violation],
    added_pool: list[_AddedSymbolEntry],
) -> tuple[list[Violation], int, int, set[str], list[tuple[SymbolInfo, SymbolInfo]]]:
    """Suppress ZL002 deletions that match a newly added symbol in this file or batch with >=0.80 similarity."""
    if not added_pool:
        return violations, 0, 0, set(), []

    before_by_key: dict[tuple[str, int], SymbolInfo] = {
        (sym.qualified_name, sym.line): sym for sym in ctx.before_symbols
    }

    kept: list[Violation] = []
    moves_detected = 0
    moved_lines = 0
    moved_same_name: set[str] = set()
    same_file_renames: list[tuple[SymbolInfo, SymbolInfo]] = []

    for violation in violations:
        if violation.rule != "ZL002":
            kept.append(violation)
            continue

        deleted_sym = before_by_key.get((violation.symbol, violation.line))
        if deleted_sym is None:
            kept.append(violation)
            continue

        deleted_fp = fingerprint_symbol(deleted_sym, ctx.before_bytes)
        if deleted_fp.token_count < _MIN_FINGERPRINT_TOKENS:
            kept.append(violation)
            continue

        best_entry: _AddedSymbolEntry | None = None
        best_score = 0.0
        for candidate in added_pool:
            if candidate.claimed or candidate.language != ctx.language:
                continue
            score = structural_similarity(deleted_fp, candidate.fingerprint)
            if score >= MOVE_SIMILARITY_THRESHOLD and score > best_score:
                best_score = score
                best_entry = candidate

        if best_entry is not None:
            best_entry.claimed = True
            moves_detected += 1
            if best_entry.file_index != ctx.file_index:
                moved_lines += _non_empty_line_count(node_text(deleted_sym.node, ctx.before_bytes))
            if best_entry.symbol.name == deleted_sym.name:
                moved_same_name.add(deleted_sym.name)
            if best_entry.file_index == ctx.file_index:
                same_file_renames.append((deleted_sym, best_entry.symbol))
        else:
            kept.append(violation)

    return kept, moves_detected, moved_lines, moved_same_name, same_file_renames


def _filter_mass_deletion_for_moves(
    ctx: _ParsedFileContext,
    violations: list[Violation],
    moved_lines: int,
    cfg: Config,
) -> list[Violation]:
    """Suppress ZL005 if net unmoved line drop stays within max_line_drop_percent after cross-file splits."""
    if moved_lines <= 0:
        return violations
    net_ratio = _line_drop_ratio(ctx.before_source, ctx.after_source, moved_lines=moved_lines)
    if (net_ratio * 100.0) <= cfg.max_line_drop_percent:
        return [v for v in violations if v.rule != "ZL005"]
    return violations


def _build_feature_vector(
    ctx: _ParsedFileContext,
    violations: Sequence[Violation],
    moves_detected: int,
    moved_lines: int,
) -> FeatureVector:
    guard_loss = 0
    for v in violations:
        if v.rule == "ZL004":
            match = _GUARD_LOST_RE.search(v.message)
            guard_loss += int(match.group(1)) if match else 1

    max_cc_drop = (
        0.0
        if ctx.syntax_broken
        else compute_max_complexity_drop_ratio(
            ctx.before_source,
            ctx.after_source,
            ctx.before_tree,
            ctx.after_tree,
            ctx.language,
        )
    )

    return FeatureVector(
        line_drop_ratio=_line_drop_ratio(ctx.before_source, ctx.after_source, moved_lines=moved_lines),
        symbol_loss_count=sum(1 for v in violations if v.rule == "ZL002"),
        moves_detected=moves_detected,
        max_complexity_drop_ratio=max_cc_drop,
        guard_loss_count=guard_loss,
        syntax_errors=sum(1 for v in violations if v.rule == "ZL000"),
    )


def _changed_symbol_names(ctx: _ParsedFileContext) -> list[str]:
    before_by_name = {s.qualified_name: s for s in ctx.before_symbols}
    after_by_name = {s.qualified_name: s for s in ctx.after_symbols}
    changed: list[str] = []
    for qname, b_sym in before_by_name.items():
        a_sym = after_by_name.get(qname)
        if a_sym is None or node_text(b_sym.node, ctx.before_bytes) != node_text(a_sym.node, ctx.after_bytes):
            changed.append(qname)
    return changed


def _evaluate_parsed_context(
    ctx: _ParsedFileContext,
    *,
    cfg: Config,
    active_rules: Sequence[Rule],
    added_pool: list[_AddedSymbolEntry],
    batch_after_calls: dict[str, list[CallSite]],
    graph: RepoGraphIndex | None,
    t0: float,
) -> CheckResult:
    violations: list[Violation] = []
    file_is_test = is_test_file(ctx.file_path)
    active_rule_ids = {r.rule_id for r in active_rules}

    for rule in active_rules:
        rid = rule.rule_id
        if rid in _ENGINE_MANAGED_RULES:
            continue
        if not cfg.is_rule_enabled(rid):
            continue
        if rid == "ZL007" and not file_is_test:
            continue
        if ctx.syntax_broken and rid in _SYNTAX_SHORT_CIRCUIT_RULES:
            continue

        severity: ActiveSeverity = "warn" if cfg.rule_severity(rid) == "warn" else "error"
        found = rule.check(
            ctx.before_source,
            ctx.after_source,
            ctx.before_tree,
            ctx.after_tree,
            ctx.language,
            cfg,
        )
        for item in found:
            violations.append(replace(item, file=ctx.file_path, severity=severity))

    violations, moves_detected, moved_lines, moved_same_name, same_file_renames = (
        _resolve_moves_and_renames(ctx, violations, added_pool)
    )
    violations = _filter_mass_deletion_for_moves(ctx, violations, moved_lines, cfg)

    broken_callers: list[dict] = []
    edited_blocks: list[dict] = []
    deleted_blocks: list[dict] = []

    if not ctx.syntax_broken:
        # Stage 1b: ZL009 — Broken Call-Graph check (deleted/arity-broken live callers)
        if "ZL009" in active_rule_ids and cfg.is_rule_enabled("ZL009"):
            cg_violations, broken_callers = check_broken_call_graph(
                file_path=ctx.file_path,
                language=ctx.language,
                before_source=ctx.before_source,
                after_source=ctx.after_source,
                before_bytes=ctx.before_bytes,
                after_bytes=ctx.after_bytes,
                before_symbols=ctx.before_symbols,
                after_symbols=ctx.after_symbols,
                config=cfg,
                graph=graph,
                batch_after_calls=batch_after_calls,
                moved_same_name=moved_same_name,
            )
            violations.extend(cg_violations)

        # Stage 1c: ZL010 — Block-Level Control-Flow Diff & Collateral Deletion
        if "ZL010" in active_rule_ids:
            blk_violations, edited_blocks, deleted_blocks = analyze_block_diffs(
                ctx.before_source,
                ctx.after_source,
                ctx.before_bytes,
                ctx.after_bytes,
                ctx.before_symbols,
                ctx.after_symbols,
                ctx.language,
                cfg,
                renamed_pairs=same_file_renames,
            )
            for item in blk_violations:
                violations.append(replace(item, file=ctx.file_path))

    # Build blast-radius context from repo graph + block diff
    impacted_files: set[str] = {b["file"] for b in broken_callers if b.get("file")}
    downstream_callees: set[str] = set()
    for blk in deleted_blocks:
        downstream_callees.update(blk.get("calls_made", []))
    if graph is not None and graph.exists() and not ctx.syntax_broken:
        changed_syms = _changed_symbol_names(ctx)
        if changed_syms:
            hood = graph.get_impact_neighborhood(changed_syms, max_hops=2)
            impacted_files.update(hood.caller_files)
            downstream_callees.update(hood.downstream_callees)

    blast_radius = BlastRadius(
        impacted_files=sorted(impacted_files),
        broken_callers=broken_callers,
        downstream_callees=sorted(downstream_callees),
        edited_blocks=edited_blocks,
        deleted_blocks=deleted_blocks,
    )

    # Deduplicate redundant ZL004/ZL010 warnings on test functions already flagged by ZL007.
    if file_is_test:
        zl007_symbols = {v.symbol for v in violations if v.rule == "ZL007" and v.symbol}
        if zl007_symbols:
            violations = [
                v
                for v in violations
                if not (v.rule in ("ZL004", "ZL010") and v.symbol in zl007_symbols)
            ]

    violations.sort(key=lambda v: (0 if v.severity == "error" else 1, v.line, v.rule, v.symbol))
    feature_vector = _build_feature_vector(ctx, violations, moves_detected, moved_lines)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return CheckResult(
        file=ctx.file_path,
        language=ctx.language,
        violations=violations,
        elapsed_ms=elapsed_ms,
        feature_vector=feature_vector,
        blast_radius=blast_radius,
    )


def _parse_context(
    before_source: str,
    after_source: str,
    *,
    file_index: int,
    language: str,
    file_path: str,
) -> _ParsedFileContext:
    before_bytes = before_source.encode("utf-8", errors="replace")
    after_bytes = after_source.encode("utf-8", errors="replace")
    before_tree = parse_source(before_bytes, language)
    after_tree = parse_source(after_bytes, language)
    syntax_broken = after_tree.root_node.has_error and not before_tree.root_node.has_error
    before_symbols = extract_symbols(before_tree, before_bytes, language)
    after_symbols = [] if syntax_broken else extract_symbols(after_tree, after_bytes, language)
    after_calls = (
        []
        if syntax_broken
        else extract_call_sites(after_tree, after_bytes, language, symbols=after_symbols)
    )
    return _ParsedFileContext(
        file_index=file_index,
        file_path=file_path,
        language=language,
        before_source=before_source,
        after_source=after_source,
        before_bytes=before_bytes,
        after_bytes=after_bytes,
        before_tree=before_tree,
        after_tree=after_tree,
        before_symbols=before_symbols,
        after_symbols=after_symbols,
        after_calls=after_calls,
        syntax_broken=syntax_broken,
    )


def check_source(
    before_source: str,
    after_source: str,
    *,
    language: str | None = None,
    file_path: str = "<memory>",
    config: Config | None = None,
    rules: Sequence[Rule] | None = None,
    graph: RepoGraphIndex | None = None,
) -> CheckResult:
    """Compare before and after source strings through the multi-stage AST & graph firewall."""
    t0 = time.perf_counter()
    cfg = config or Config()
    raw_lang = language or detect_language(file_path)
    if raw_lang is None:
        suffix = Path(file_path).suffix or "<no extension>"
        return CheckResult(
            file=file_path,
            language=None,
            skipped=True,
            skip_reason=f"Unsupported file type: {suffix}",
        )
    resolved_lang = resolve_language_name(raw_lang) or raw_lang

    if rules is None and before_source == after_source:
        return CheckResult(
            file=file_path,
            language=resolved_lang,
            violations=[],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if is_roblox_xml_file(file_path):
        return check_roblox_xml_change(
            FileChange(file_path, before_source, after_source, resolved_lang),
            config=cfg,
            graph=graph,
        )

    if not is_native_ts_language(resolved_lang):
        return check_universal_batch(
            [(FileChange(file_path, before_source, after_source, resolved_lang), resolved_lang)],
            config=cfg,
            graph=graph,
        )[0]

    ctx = _parse_context(
        before_source,
        after_source,
        file_index=0,
        language=resolved_lang,
        file_path=file_path,
    )
    active_rules = rules if rules is not None else get_default_rules()
    added_pool = _collect_newly_added_symbols(ctx) if not ctx.syntax_broken else []
    batch_after_calls = {ctx.file_path.replace("\\", "/"): ctx.after_calls}
    return _evaluate_parsed_context(
        ctx,
        cfg=cfg,
        active_rules=active_rules,
        added_pool=added_pool,
        batch_after_calls=batch_after_calls,
        graph=graph,
        t0=t0,
    )


def check_batch(
    changes: Sequence[FileChange],
    *,
    config: Config | None = None,
    rules: Sequence[Rule] | None = None,
    graph: RepoGraphIndex | None = None,
) -> list[CheckResult]:
    """Check a multi-file transaction with cross-file move, call-graph, and block-diff resolution."""
    cfg = config or Config()
    active_rules = rules if rules is not None else get_default_rules()

    parsed_entries: list[tuple[int, _ParsedFileContext | None, CheckResult | None, float]] = []
    universal_items: list[tuple[int, FileChange, str]] = []
    added_pool: list[_AddedSymbolEntry] = []
    batch_after_calls: dict[str, list[CallSite]] = {}

    for idx, change in enumerate(changes):
        t0 = time.perf_counter()
        raw_lang = change.language or detect_language(change.file_path)
        lang = (resolve_language_name(raw_lang) or raw_lang) if raw_lang else None
        if lang is None:
            suffix = Path(change.file_path).suffix or "<no extension>"
            parsed_entries.append(
                (
                    idx,
                    None,
                    CheckResult(
                        file=change.file_path,
                        language=None,
                        skipped=True,
                        skip_reason=f"Unsupported file type: {suffix}",
                    ),
                    t0,
                )
            )
            continue

        if rules is None and change.before_source == change.after_source:
            parsed_entries.append(
                (
                    idx,
                    None,
                    CheckResult(
                        file=change.file_path,
                        language=lang,
                        violations=[],
                        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                    ),
                    t0,
                )
            )
            continue

        if is_roblox_xml_file(change.file_path):
            parsed_entries.append(
                (
                    idx,
                    None,
                    check_roblox_xml_change(change, config=cfg, graph=graph),
                    t0,
                )
            )
            continue

        if not is_native_ts_language(lang):
            universal_items.append((idx, change, lang))
            parsed_entries.append((idx, None, None, t0))
            continue

        ctx = _parse_context(
            change.before_source,
            change.after_source,
            file_index=idx,
            language=lang,
            file_path=change.file_path,
        )
        if not ctx.syntax_broken:
            added_pool.extend(_collect_newly_added_symbols(ctx))
            batch_after_calls[ctx.file_path.replace("\\", "/")] = ctx.after_calls
        parsed_entries.append((idx, ctx, None, t0))

    universal_results_by_idx: dict[int, CheckResult] = {}
    if universal_items:
        u_results = check_universal_batch(
            [(ch, lng) for _, ch, lng in universal_items],
            config=cfg,
            graph=graph,
        )
        for (idx, _ch, _lng), u_res in zip(universal_items, u_results):
            universal_results_by_idx[idx] = u_res

    results: list[CheckResult] = []
    for idx, ctx, shortcut_result, t0 in parsed_entries:
        if idx in universal_results_by_idx:
            results.append(universal_results_by_idx[idx])
            continue
        if shortcut_result is not None or ctx is None:
            assert shortcut_result is not None
            results.append(shortcut_result)
            continue
        results.append(
            _evaluate_parsed_context(
                ctx,
                cfg=cfg,
                active_rules=active_rules,
                added_pool=added_pool,
                batch_after_calls=batch_after_calls,
                graph=graph,
                t0=t0,
            )
        )

    return results


def check_files(
    before_path: Path | str,
    after_path: Path | str,
    *,
    config: Config | None = None,
    display_path: str | None = None,
    graph: RepoGraphIndex | None = None,
) -> CheckResult:
    """Compare two files on disk using detected Tree-sitter language grammar."""
    before_p = Path(before_path)
    after_p = Path(after_path)
    target_display = display_path if display_path is not None else str(after_p)

    language = (
        (detect_language_explicit(display_path) if display_path else None)
        or detect_language_explicit(after_p)
        or detect_language_explicit(before_p)
    )
    if language is None:
        suffix = Path(target_display).suffix or "<no extension>"
        return CheckResult(
            file=target_display,
            language=None,
            skipped=True,
            skip_reason=f"Unsupported file type: {suffix}",
        )

    before_text, before_skip = _read_text_or_skip(before_p)
    if before_text is None:
        return CheckResult(file=target_display, language=language, skipped=True, skip_reason=before_skip)

    after_text, after_skip = _read_text_or_skip(after_p)
    if after_text is None:
        return CheckResult(file=target_display, language=language, skipped=True, skip_reason=after_skip)

    return check_source(
        before_text,
        after_text,
        language=language,
        file_path=target_display,
        config=config,
        graph=graph,
    )


def check_file_against_source(
    before_source: str,
    after_path: Path | str,
    *,
    config: Config | None = None,
    display_path: str | None = None,
    graph: RepoGraphIndex | None = None,
) -> CheckResult:
    """Compare an in-memory before snapshot against an edited file on disk."""
    after_p = Path(after_path)
    target_display = display_path if display_path is not None else str(after_p)

    language = (detect_language_explicit(display_path) if display_path else None) or detect_language_explicit(after_p)
    if language is None:
        suffix = Path(target_display).suffix or "<no extension>"
        return CheckResult(
            file=target_display,
            language=None,
            skipped=True,
            skip_reason=f"Unsupported file type: {suffix}",
        )

    after_text, after_skip = _read_text_or_skip(after_p)
    if after_text is None:
        return CheckResult(file=target_display, language=language, skipped=True, skip_reason=after_skip)

    return check_source(
        before_source,
        after_text,
        language=language,
        file_path=target_display,
        config=config,
        graph=graph,
    )


def aggregate_status(results: Sequence[CheckResult]) -> Literal["BLOCKED", "CLEAN"]:
    """Return BLOCKED if any result contains an error-severity violation, else CLEAN."""
    return "BLOCKED" if any(result.status == "BLOCKED" for result in results) else "CLEAN"
