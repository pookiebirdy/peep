# block_diff.py — Python 3.11+, ZeroLemma Gate. Block-level control-flow decomposition and collateral deletion differ.

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from zerolemma.fingerprint import StructuralFingerprint, _collect_structural_tokens, structural_similarity
from zerolemma.languages import get_spec
from zerolemma.parser import COMMENT_NODE_TYPES, node_end_line, node_line, node_text, walk_nodes

if TYPE_CHECKING:
    from tree_sitter import Node

BlockStatus = Literal["UNCHANGED", "MODIFIED", "ADDED", "SILENTLY_DELETED"]

UNCHANGED_SIMILARITY_THRESHOLD = 0.95
MODIFIED_SIMILARITY_THRESHOLD = 0.45
MIN_BLOCKS_FOR_COLLATERAL_CHECK = 3

_GUARD_EXIT_TYPES: frozenset[str] = frozenset(
    {"return_statement", "return_expression", "raise_statement", "throw_statement"}
)

_CONTROL_BLOCK_LABELS: dict[str, str] = {
    "if_statement": "if",
    "if_expression": "if",
    "for_statement": "for",
    "for_in_statement": "for",
    "for_range_loop": "for",
    "foreach_statement": "for",
    "for_expression": "for",
    "while_statement": "while",
    "while_expression": "while",
    "do_statement": "while",
    "loop_expression": "loop",
    "switch_statement": "switch",
    "expression_switch_statement": "switch",
    "type_switch_statement": "switch",
    "select_statement": "select",
    "match_statement": "match",
    "match_expression": "match",
    "try_statement": "try",
    "finally_clause": "finally",
    "with_statement": "with",
    "using_statement": "using",
    "defer_statement": "defer",
}


@dataclass(frozen=True, slots=True)
class LogicalBlock:
    """Single top-level logical block (control-flow, guard, or downstream call) inside a function."""

    block_type: str
    line: int
    end_line: int
    condition_fingerprint: str
    body_fingerprint: StructuralFingerprint
    calls_made: tuple[str, ...]
    has_guard: bool
    snippet: str

    def to_dict(self, symbol: str, status: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {
            "symbol": symbol,
            "block_type": self.block_type,
            "line": self.line,
            "end_line": self.end_line,
            "calls_made": list(self.calls_made),
            "has_guard": self.has_guard,
        }
        if status:
            payload["status"] = status
        return payload


@dataclass(frozen=True, slots=True)
class BlockDiffItem:
    """Aligned diff entry between a before-block and after-block."""

    status: BlockStatus
    symbol: str
    before_block: LogicalBlock | None
    after_block: LogicalBlock | None
    similarity: float


@dataclass(slots=True)
class FunctionBlockDiff:
    """Full block-level diff result for one matched function or method."""

    symbol: str
    before_count: int
    after_count: int
    items: list[BlockDiffItem] = field(default_factory=list)
    collateral_deletions: list[LogicalBlock] = field(default_factory=list)


def _fingerprint_node(node: Node, source_bytes: bytes) -> StructuralFingerprint:
    from collections import Counter

    seq = _collect_structural_tokens(node, source_bytes)
    digest = hashlib.sha256("|".join(seq).encode("utf-8")).hexdigest()
    tokens: Counter[str] = Counter(seq)
    bigrams: Counter[tuple[str, str]] = Counter(
        (seq[i], seq[i + 1]) for i in range(len(seq) - 1)
    )
    return StructuralFingerprint(
        structural_hash=digest,
        tokens=tokens,
        bigrams=bigrams,
        token_count=len(seq),
    )


def _extract_calls_in_subtree(node: Node, source_bytes: bytes, language: str) -> tuple[str, ...]:
    spec = get_spec(language)
    found: list[str] = []
    seen: set[str] = set()
    for sub in walk_nodes(node):
        if sub.type not in spec.call_nodes:
            continue
        fn = sub.child_by_field_name("function")
        if fn is None:
            continue
        raw = " ".join(node_text(fn, source_bytes).split()).strip()
        parts = re.split(r"(?:\?\.|\.|::|->)", raw)
        leaf = parts[-1].split("<", 1)[0].strip() if parts else raw
        if leaf and re.match(r"^[A-Za-z_]\w*$", leaf) and leaf not in seen:
            seen.add(leaf)
            found.append(leaf)
    return tuple(found)


def _contains_guard_exit(node: Node) -> bool:
    for sub in walk_nodes(node):
        if sub.type in _GUARD_EXIT_TYPES or sub.type == "assert_statement":
            return True
    return False


def _condition_hash(node: Node, source_bytes: bytes) -> str:
    cond = node.child_by_field_name("condition")
    if cond is None:
        return ""
    fp = _fingerprint_node(cond, source_bytes)
    return fp.structural_hash


def _snippet_of(node: Node, source_bytes: bytes) -> str:
    raw = node_text(node, source_bytes)
    first = raw.splitlines()[0].strip() if raw else ""
    return first[:117] + "..." if len(first) > 120 else first


def _unwrap_body_statements(func_node: Node, language: str) -> list[Node]:
    body = func_node.child_by_field_name("body") or func_node
    children = [c for c in body.named_children if c.type not in COMMENT_NODE_TYPES]
    # Go wraps block contents inside a `statement_list` node.
    if language == "go" and len(children) == 1 and children[0].type == "statement_list":
        children = [c for c in children[0].named_children if c.type not in COMMENT_NODE_TYPES]
    return children


def extract_logical_blocks(func_node: Node, source_bytes: bytes, language: str) -> list[LogicalBlock]:
    """Decompose a function body into ordered control-flow, guard, and downstream-call logical blocks."""
    spec = get_spec(language)
    statements = _unwrap_body_statements(func_node, language)
    blocks: list[LogicalBlock] = []

    for stmt in statements:
        stype = stmt.type
        if stype in COMMENT_NODE_TYPES or stype == "empty_statement":
            continue

        # Control-flow blocks (if/for/while/loop/switch/match/try/with/defer)
        if stype in _CONTROL_BLOCK_LABELS:
            base_label = _CONTROL_BLOCK_LABELS[stype]
            has_guard = base_label == "if" and _contains_guard_exit(stmt)
            block_label = "guard_if" if has_guard else base_label
            calls = _extract_calls_in_subtree(stmt, source_bytes, language)
            blocks.append(
                LogicalBlock(
                    block_type=block_label,
                    line=node_line(stmt),
                    end_line=node_end_line(stmt),
                    condition_fingerprint=_condition_hash(stmt, source_bytes),
                    body_fingerprint=_fingerprint_node(stmt, source_bytes),
                    calls_made=calls,
                    has_guard=has_guard,
                    snippet=_snippet_of(stmt, source_bytes),
                )
            )
            # Extract explicit finally cleanup block inside try_statement as its own tracked unit
            if stype == "try_statement":
                for child in stmt.named_children:
                    if child.type == "finally_clause":
                        blocks.append(
                            LogicalBlock(
                                block_type="finally",
                                line=node_line(child),
                                end_line=node_end_line(child),
                                condition_fingerprint="",
                                body_fingerprint=_fingerprint_node(child, source_bytes),
                                calls_made=_extract_calls_in_subtree(child, source_bytes, language),
                                has_guard=False,
                                snippet=_snippet_of(child, source_bytes),
                            )
                        )
            continue

        # Standalone assertion guards
        if stype == "assert_statement":
            blocks.append(
                LogicalBlock(
                    block_type="assert",
                    line=node_line(stmt),
                    end_line=node_end_line(stmt),
                    condition_fingerprint="",
                    body_fingerprint=_fingerprint_node(stmt, source_bytes),
                    calls_made=_extract_calls_in_subtree(stmt, source_bytes, language),
                    has_guard=True,
                    snippet=_snippet_of(stmt, source_bytes),
                )
            )
            continue

        # Standalone downstream call statements (e.g. `audit_log(...)`, `emit_event(...)`)
        calls = _extract_calls_in_subtree(stmt, source_bytes, language)
        if calls and stype in ("expression_statement", "call_expression", "invocation_expression"):
            blocks.append(
                LogicalBlock(
                    block_type="call",
                    line=node_line(stmt),
                    end_line=node_end_line(stmt),
                    condition_fingerprint="",
                    body_fingerprint=_fingerprint_node(stmt, source_bytes),
                    calls_made=calls,
                    has_guard=False,
                    snippet=_snippet_of(stmt, source_bytes),
                )
            )
            continue

        # Unwrap Rust/JS/TS expression_statement containing an if/match/loop expression
        if stype == "expression_statement" and len(stmt.named_children) == 1:
            inner = stmt.named_children[0]
            if inner.type in _CONTROL_BLOCK_LABELS:
                base_label = _CONTROL_BLOCK_LABELS[inner.type]
                has_guard = base_label == "if" and _contains_guard_exit(inner)
                block_label = "guard_if" if has_guard else base_label
                blocks.append(
                    LogicalBlock(
                        block_type=block_label,
                        line=node_line(inner),
                        end_line=node_end_line(inner),
                        condition_fingerprint=_condition_hash(inner, source_bytes),
                        body_fingerprint=_fingerprint_node(inner, source_bytes),
                        calls_made=_extract_calls_in_subtree(inner, source_bytes, language),
                        has_guard=has_guard,
                        snippet=_snippet_of(inner, source_bytes),
                    )
                )
                continue

        # Ignore trivial variable declarations / plain returns unless they contain calls
        if stype in spec.return_nodes and calls:
            blocks.append(
                LogicalBlock(
                    block_type="return_call",
                    line=node_line(stmt),
                    end_line=node_end_line(stmt),
                    condition_fingerprint="",
                    body_fingerprint=_fingerprint_node(stmt, source_bytes),
                    calls_made=calls,
                    has_guard=False,
                    snippet=_snippet_of(stmt, source_bytes),
                )
            )

    return blocks


def _block_pair_score(b: LogicalBlock, a: LogicalBlock) -> float:
    sim = structural_similarity(b.body_fingerprint, a.body_fingerprint)
    # Exact call overlap boost for call blocks whose arguments changed slightly
    if b.block_type == a.block_type == "call" and b.calls_made and a.calls_made:
        overlap = len(set(b.calls_made) & set(a.calls_made)) / max(len(set(b.calls_made)), len(set(a.calls_made)))
        sim = max(sim, overlap * 0.90)
    # Same control-flow kind and identical condition is clearly a modified version of the same block
    if b.block_type == a.block_type and b.condition_fingerprint and b.condition_fingerprint == a.condition_fingerprint:
        sim = max(sim, 0.72)
    return sim


def diff_function_blocks(
    symbol_name: str,
    before_node: Node,
    after_node: Node,
    before_bytes: bytes,
    after_bytes: bytes,
    language: str,
    *,
    extracted_helper_blocks: list[LogicalBlock] | None = None,
) -> FunctionBlockDiff:
    """Align logical blocks between before and after function bodies and detect collateral deletions."""
    before_blocks = extract_logical_blocks(before_node, before_bytes, language)
    after_blocks = extract_logical_blocks(after_node, after_bytes, language)

    result = FunctionBlockDiff(
        symbol=symbol_name,
        before_count=len(before_blocks),
        after_count=len(after_blocks),
    )

    if not before_blocks and not after_blocks:
        return result

    matched_before: dict[int, tuple[int, float]] = {}
    matched_after: set[int] = set()

    # Pass 1: exact / near-identical structural matches (>= 0.95) preserving order
    for bi, b_blk in enumerate(before_blocks):
        best_ai: int | None = None
        best_score = 0.0
        for ai, a_blk in enumerate(after_blocks):
            if ai in matched_after:
                continue
            if b_blk.block_type != a_blk.block_type:
                continue
            score = _block_pair_score(b_blk, a_blk)
            if score >= UNCHANGED_SIMILARITY_THRESHOLD and score > best_score:
                best_score = score
                best_ai = ai
        if best_ai is not None:
            matched_before[bi] = (best_ai, best_score)
            matched_after.add(best_ai)

    # Pass 2: modified focal blocks (0.45 <= sim < 0.95, compatible block category)
    scored_pairs: list[tuple[float, int, int]] = []
    for bi, b_blk in enumerate(before_blocks):
        if bi in matched_before:
            continue
        for ai, a_blk in enumerate(after_blocks):
            if ai in matched_after:
                continue
            compatible = (
                b_blk.block_type == a_blk.block_type
                or ({b_blk.block_type, a_blk.block_type} <= {"if", "guard_if"})
            )
            if not compatible:
                continue
            score = _block_pair_score(b_blk, a_blk)
            if score >= MODIFIED_SIMILARITY_THRESHOLD:
                # Slight tie-break bonus for closer relative positions
                pos_bonus = 0.02 if abs(bi - ai) <= 1 else 0.0
                scored_pairs.append((score + pos_bonus, bi, ai))

    scored_pairs.sort(reverse=True)
    for raw_score, bi, ai in scored_pairs:
        if bi in matched_before or ai in matched_after:
            continue
        matched_before[bi] = (ai, min(raw_score, 0.94))
        matched_after.add(ai)

    # Collect all calls preserved anywhere in after_blocks (for moved-call check)
    all_after_calls: set[str] = set()
    for a_blk in after_blocks:
        all_after_calls.update(a_blk.calls_made)

    # Detect null-safe optional chaining / nullish coalescing replacing null-check guard_if blocks
    after_raw = node_text(after_node, after_bytes)
    before_raw = node_text(before_node, before_bytes)
    added_nullsafe = (
        language in ("javascript", "typescript", "tsx", "csharp")
        and (after_raw.count("?.") + after_raw.count("??"))
        > (before_raw.count("?.") + before_raw.count("??"))
    )

    helper_blocks = extracted_helper_blocks or []

    def _extracted_to_called_helper(blk: LogicalBlock) -> bool:
        for h_blk in helper_blocks:
            if blk.condition_fingerprint and blk.condition_fingerprint == h_blk.condition_fingerprint:
                return True
            if structural_similarity(blk.body_fingerprint, h_blk.body_fingerprint) >= 0.60:
                return True
            if blk.calls_made and set(blk.calls_made).issubset(set(h_blk.calls_made)):
                return True
        return False

    has_edit_elsewhere = False
    silently_deleted: list[LogicalBlock] = []

    for bi, b_blk in enumerate(before_blocks):
        if bi in matched_before:
            ai, sim = matched_before[bi]
            a_blk = after_blocks[ai]
            status: BlockStatus = "UNCHANGED" if sim >= UNCHANGED_SIMILARITY_THRESHOLD else "MODIFIED"
            if status == "MODIFIED":
                has_edit_elsewhere = True
            result.items.append(BlockDiffItem(status, symbol_name, b_blk, a_blk, sim))
        else:
            # Skip blocks cleanly extracted into a newly added helper invoked by this function.
            if _extracted_to_called_helper(b_blk):
                continue
            # Skip null-check guard_ifs refactored into optional chaining (?.) / nullish coalescing (??).
            if (
                added_nullsafe
                and b_blk.block_type == "guard_if"
                and not b_blk.calls_made
                and ("null" in b_blk.snippet or "undefined" in b_blk.snippet)
            ):
                continue
            # If the block's calls were all migrated into a surviving/added block, treat as refactored, not lost.
            calls_preserved = bool(b_blk.calls_made) and set(b_blk.calls_made).issubset(all_after_calls)
            if calls_preserved and not b_blk.has_guard:
                continue
            result.items.append(BlockDiffItem("SILENTLY_DELETED", symbol_name, b_blk, None, 0.0))
            silently_deleted.append(b_blk)

    for ai, a_blk in enumerate(after_blocks):
        if ai not in matched_after:
            has_edit_elsewhere = True
            result.items.append(BlockDiffItem("ADDED", symbol_name, None, a_blk, 0.0))

    # Collateral block deletion fires when a multi-block function (>=3 blocks) had an edit elsewhere
    # OR kept surviving sibling blocks while silently dropping a significant control/guard/call block.
    surviving_blocks = sum(1 for item in result.items if item.status in ("UNCHANGED", "MODIFIED"))
    if (
        len(before_blocks) >= MIN_BLOCKS_FOR_COLLATERAL_CHECK
        and surviving_blocks >= 1
        and (has_edit_elsewhere or len(after_blocks) >= 2)
        and silently_deleted
    ):
        for deleted_blk in silently_deleted:
            is_significant = (
                deleted_blk.block_type in ("guard_if", "if", "try", "finally", "assert", "defer", "for", "while", "switch", "match")
                or bool(deleted_blk.calls_made)
            )
            if is_significant:
                result.collateral_deletions.append(deleted_blk)

    return result
