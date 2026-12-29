# broken_call_graph.py — Python 3.11+, ZeroLemma Gate. ZL009 rule detecting deleted/signature-broken live callers.

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

from zerolemma.languages import EXTENSION_MAP
from zerolemma.parser import (
    CallSite,
    ParamSpec,
    SymbolInfo,
    extract_symbol_params,
    get_line_snippet,
)
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from zerolemma.config import Config
    from zerolemma.graph import CallerRef, RepoGraphIndex

_CALLABLE_KINDS: frozenset[str] = frozenset({"function", "method", "constructor"})
_COMPATIBLE_LANG_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"javascript", "typescript", "tsx"}),
)


def _languages_compatible(lang_a: str, lang_b: str | None) -> bool:
    if lang_b is None:
        return True
    if lang_a == lang_b:
        return True
    return any(lang_a in grp and lang_b in grp for grp in _COMPATIBLE_LANG_GROUPS)


def _file_language_by_ext(file_path: str) -> str | None:
    dot = file_path.rfind(".")
    if dot == -1:
        return None
    return EXTENSION_MAP.get(file_path[dot:].lower())


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def _arity_incompatible(arg_count: int, has_variadic: bool, spec: ParamSpec) -> bool:
    if has_variadic:
        return False
    if arg_count < spec.min_args:
        return True
    if spec.max_args is not None and arg_count > spec.max_args:
        return True
    return False


def _format_arity(spec: ParamSpec) -> str:
    if spec.max_args is None:
        return f"{spec.min_args}+"
    if spec.min_args == spec.max_args:
        return f"{spec.min_args}"
    return f"{spec.min_args}..{spec.max_args}"


def _format_caller_list(callers: list[CallerRef], limit: int = 3) -> str:
    parts: list[str] = []
    for ref in callers[:limit]:
        scope = f" ({ref.caller_symbol})" if ref.caller_symbol and ref.caller_symbol != "<module>" else ""
        parts.append(f"{ref.file_path}:{ref.line}{scope}")
    if len(callers) > limit:
        parts.append(f"+{len(callers) - limit} more")
    return ", ".join(parts)


def check_broken_call_graph(
    *,
    file_path: str,
    language: str,
    before_source: str,
    after_source: str,
    before_bytes: bytes,
    after_bytes: bytes,
    before_symbols: list[SymbolInfo],
    after_symbols: list[SymbolInfo],
    config: Config,
    graph: RepoGraphIndex | None,
    batch_after_calls: dict[str, list[CallSite]],
    moved_same_name: set[str],
) -> tuple[list[Violation], list[dict[str, Any]]]:
    """Check whether deleted symbols or breaking signature changes break live callers in graph.db or batch."""
    if not config.is_rule_enabled("ZL009"):
        return [], []

    batch_files = set(batch_after_calls.keys())
    norm_file = file_path.replace("\\", "/")

    def _collect_live_callers(sym: SymbolInfo, *, ignore_deleted_self: bool) -> list[CallerRef]:
        from zerolemma.graph import CallerRef

        callers: list[CallerRef] = []
        # 1. External callers from graph.db (excluding files updated in this batch)
        if graph is not None and graph.exists():
            for ref in graph.get_callers(sym.qualified_name, exclude_files=batch_files):
                if not _languages_compatible(language, _file_language_by_ext(ref.file_path)):
                    continue
                callers.append(ref)

        # 2. Updated call sites from ALL files in the current batch (including same file)
        for other_file, calls in batch_after_calls.items():
            if not _languages_compatible(language, _file_language_by_ext(other_file)):
                continue
            for call in calls:
                if call.callee_leaf != sym.name and call.callee_name != sym.qualified_name:
                    continue
                if ignore_deleted_self and other_file == norm_file and call.caller_symbol == sym.qualified_name:
                    continue
                callers.append(
                    CallerRef(
                        file_path=other_file,
                        caller_symbol=call.caller_symbol,
                        callee_name=call.callee_name,
                        arg_count=call.arg_count,
                        has_variadic=call.has_variadic,
                        line=call.line,
                    )
                )

        # Deduplicate by (file_path, line, caller_symbol)
        dedup: list[CallerRef] = []
        seen: set[tuple[str, int, str]] = set()
        for ref in callers:
            key = (ref.file_path, ref.line, ref.caller_symbol)
            if key not in seen:
                seen.add(key)
                dedup.append(ref)
        return dedup

    before_callables = [s for s in before_symbols if s.kind in _CALLABLE_KINDS]
    after_callables = [s for s in after_symbols if s.kind in _CALLABLE_KINDS]
    after_counts = Counter(s.qualified_name for s in after_callables)
    before_counts = Counter(s.qualified_name for s in before_callables)

    severity = _active_severity(config, "ZL009")
    violations: list[Violation] = []
    broken_records: list[dict[str, Any]] = []

    # 1. Deleted (or renamed-without-updating-callers) symbols that still have live callers.
    seen_deleted: set[str] = set()
    for sym in before_callables:
        if after_counts[sym.qualified_name] > 0:
            continue
        if sym.qualified_name in seen_deleted or sym.name in moved_same_name:
            continue
        if config.is_symbol_allowed_deleted(sym.qualified_name):
            continue
        seen_deleted.add(sym.qualified_name)

        live_callers = _collect_live_callers(sym, ignore_deleted_self=True)
        if not live_callers:
            continue

        caller_summary = _format_caller_list(live_callers)
        violations.append(
            Violation(
                rule="ZL009",
                name="BROKEN_CALL_GRAPH",
                severity=severity,
                file=norm_file,
                line=sym.line,
                symbol=sym.qualified_name,
                message=f"Deleted '{sym.qualified_name}' is still called by {caller_summary}",
                fix_hint=(
                    f"Restore '{sym.qualified_name}' or update all live callers ({caller_summary}) "
                    "in the same edit."
                ),
                snippet=get_line_snippet(before_source, sym.line),
            )
        )
        for ref in live_callers:
            broken_records.append(
                {
                    "file": ref.file_path,
                    "symbol": ref.caller_symbol,
                    "line": ref.line,
                    "callee": sym.qualified_name,
                    "reason": "deleted_callee",
                }
            )

    # 2. Signature arity breakage on surviving unique callables with live callers.
    after_unique = {s.qualified_name: s for s in after_callables if after_counts[s.qualified_name] == 1}
    for before_sym in before_callables:
        if before_counts[before_sym.qualified_name] != 1:
            continue
        after_sym = after_unique.get(before_sym.qualified_name)
        if after_sym is None:
            continue

        before_params = extract_symbol_params(before_sym, before_bytes, language)
        after_params = extract_symbol_params(after_sym, after_bytes, language)
        if before_params == after_params:
            continue

        tightened_min = after_params.min_args > before_params.min_args
        tightened_max = after_params.max_args is not None and (
            before_params.max_args is None or after_params.max_args < before_params.max_args
        )
        if not tightened_min and not tightened_max:
            continue

        live_callers = _collect_live_callers(after_sym, ignore_deleted_self=False)
        incompatible = [
            ref
            for ref in live_callers
            if _arity_incompatible(ref.arg_count, ref.has_variadic, after_params)
        ]
        if not incompatible:
            continue

        caller_summary = _format_caller_list(incompatible)
        violations.append(
            Violation(
                rule="ZL009",
                name="BROKEN_CALL_GRAPH",
                severity=severity,
                file=norm_file,
                line=after_sym.line,
                symbol=after_sym.qualified_name,
                message=(
                    f"Signature change on '{after_sym.qualified_name}' "
                    f"(requires {_format_arity(after_params)} args, was {_format_arity(before_params)}) "
                    f"breaks {len(incompatible)} live caller(s): {caller_summary}"
                ),
                fix_hint=(
                    f"Give new parameters on '{after_sym.qualified_name}' default values, "
                    f"or update all callers ({caller_summary}) in the same edit."
                ),
                snippet=get_line_snippet(after_source, after_sym.line),
            )
        )
        for ref in incompatible:
            broken_records.append(
                {
                    "file": ref.file_path,
                    "symbol": ref.caller_symbol,
                    "line": ref.line,
                    "callee": after_sym.qualified_name,
                    "reason": (
                        f"arity_mismatch(passed={ref.arg_count}, "
                        f"expected={_format_arity(after_params)})"
                    ),
                }
            )

    return violations, broken_records


class BrokenCallGraphRule:
    """ZL009 rule stub implementing the Rule protocol (executed with graph context by engine.py)."""

    rule_id: str = "ZL009"
    name: str = "BROKEN_CALL_GRAPH"

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree,
        after_tree,
        language: str,
        config: Config,
    ) -> list[Violation]:
        # Executed with full repo/batch graph context inside engine._evaluate_parsed_context.
        return []
