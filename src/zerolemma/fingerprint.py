# fingerprint.py — Python 3.11+, ZeroLemma Gate. Structural AST fingerprinting for rename and cross-file move detection.

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from zerolemma.parser import COMMENT_NODE_TYPES, SymbolInfo, node_text

if TYPE_CHECKING:
    from tree_sitter import Node

MOVE_SIMILARITY_THRESHOLD: float = 0.80

_IDENT_NODE_TYPES: frozenset[str] = frozenset(
    {
        "identifier",
        "property_identifier",
        "field_identifier",
        "type_identifier",
        "namespace_identifier",
        "shorthand_property_identifier",
        "shorthand_property_identifier_pattern",
        "predefined_type",
        "primitive_type",
    }
)

_LITERAL_NODE_TYPES: frozenset[str] = frozenset(
    {
        "string",
        "string_literal",
        "string_content",
        "template_string",
        "char_literal",
        "character_literal",
        "integer",
        "float",
        "number",
        "number_literal",
        "integer_literal",
        "real_literal",
        "true",
        "false",
        "none",
        "null",
        "null_literal",
        "undefined",
        "boolean_literal",
    }
)

_SKIP_PUNCT: frozenset[str] = frozenset({"(", ")", "{", "}", "[", "]", ";", ",", ":", "."})


@dataclass(frozen=True, slots=True)
class StructuralFingerprint:
    """Identifier-stripped AST structural hash and token-type multiset for a symbol body."""

    structural_hash: str
    tokens: Counter[str]
    bigrams: Counter[tuple[str, str]]
    token_count: int


def _extract_body_node(sym: SymbolInfo) -> Node:
    body = sym.node.child_by_field_name("body")
    return body if body is not None else sym.node


def _collect_structural_tokens(root: Node, source_bytes: bytes) -> list[str]:
    """Walk AST body emitting structural node types and operators while erasing identifier names."""
    seq: list[str] = []
    stack: list[Node] = [root]

    while stack:
        node = stack.pop()
        ntype = node.type
        if ntype in COMMENT_NODE_TYPES:
            continue

        if ntype in _IDENT_NODE_TYPES:
            seq.append("ID")
            continue

        if ntype in _LITERAL_NODE_TYPES:
            seq.append("LIT")
            continue

        if not node.children:
            raw = node_text(node, source_bytes).strip()
            if raw and raw not in _SKIP_PUNCT:
                seq.append(f"OP:{raw}")
            continue

        if node.is_named:
            seq.append(ntype)

        children = node.children
        for idx in range(len(children) - 1, -1, -1):
            stack.append(children[idx])

    return seq


def fingerprint_symbol(sym: SymbolInfo, source_bytes: bytes) -> StructuralFingerprint:
    """Compute a normalized AST structural fingerprint for a function, method, or class."""
    body = _extract_body_node(sym)
    seq = _collect_structural_tokens(body, source_bytes)
    joined = "|".join(seq).encode("utf-8")
    digest = hashlib.sha256(joined).hexdigest()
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


def _dice_multiset(a: Counter, b: Counter) -> float:
    total = sum(a.values()) + sum(b.values())
    if total == 0:
        return 0.0
    overlap = sum((a & b).values())
    return (2.0 * overlap) / total


def structural_similarity(a: StructuralFingerprint, b: StructuralFingerprint) -> float:
    """Compute normalized AST structural similarity in [0.0, 1.0]."""
    if a.token_count == 0 or b.token_count == 0:
        return 0.0
    if a.structural_hash == b.structural_hash:
        return 1.0

    uni = _dice_multiset(a.tokens, b.tokens)
    if a.bigrams and b.bigrams:
        bi = _dice_multiset(a.bigrams, b.bigrams)
        return (0.45 * uni) + (0.55 * bi)
    return uni
