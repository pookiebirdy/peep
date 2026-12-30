# truncation.py — Python 3.11+, ZeroLemma Gate. ZL001 AST rule blocking newly added AI lazy truncation placeholders.

from __future__ import annotations

import re
from collections import Counter
from typing import TYPE_CHECKING

from zerolemma.parser import extract_comments, get_line_snippet, node_line, node_text, walk_nodes
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Tree

    from zerolemma.config import Config

_CODE_NOUN = (
    r"(?:code|logic|implementation|functions?|methods?|class(?:es)?|"
    r"file|body|imports?|fields?|members?|helpers?|handlers?|routes?)"
)

_TRUNCATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"(?:\.\.\.|…)\s*(?:existing|rest\s+of|remaining|previous|unchanged|original)"
        rf"(?:\s+(?:the\s+)?{_CODE_NOUN})?",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:\.\.\.|…)\s*(?:same|more|other)\s+(?:{_CODE_NOUN}|as\s+before|as\s+above|here|(?:\.\.\.|…))",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:existing|rest\s+of|remaining|previous|unchanged|original)\s+"
        rf"(?:the\s+)?{_CODE_NOUN}\s*(?:\.\.\.|…)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:rest|remainder)\s+of\s+(?:the\s+)?{_CODE_NOUN}\s+"
        r"(?:remains?|stays?|goes?|is|are|unchanged|omitted|same|here)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bimplement(?:ation)?\s+"
        r"(?:omitted|unchanged|elided|truncated|skipped|hidden|"
        r"remains?\s+(?:the\s+same|unchanged)|stays?\s+(?:the\s+same|unchanged)|goes?\s+here)\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:existing|previous|original|other)\s+{_CODE_NOUN}\s+"
        r"(?:remains?|stays?|unchanged|omitted|elided|goes?\s+here|here|untouched)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bTODO\s*:\s*(?:keep|restore|add\s+back|fill\s+in|re-add)\s+"
        r"(?:the\s+)?(?:existing|previous|rest|remaining|original)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:unchanged|omitted|elided|truncated)\s+(?:for\s+brevity|below|above|here)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:\.\.\.|…)\s*(?:rest|remainder|snip(?:ped)?|etc\.?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:rest|remainder)\s+(?:omitted|elided|truncated|unchanged|stays|remains)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?://+|#+|--+)\s*[\(\[]?\s*(?:unchanged|omitted|elided|truncated|same\s+as\s+before|snip(?:ped)?)\s*[\)\]]?\s*$",
        re.IGNORECASE,
    ),
)

_BARE_ELLIPSIS_LINE_RE = re.compile(r"^(?://+|#+|--+)\s*(?:\.\.\.|…)\s*$")


def _is_bare_ellipsis_comment(raw: str) -> bool:
    stripped = raw.strip()
    if _BARE_ELLIPSIS_LINE_RE.match(stripped):
        return True
    if stripped.startswith("--[[") and stripped.endswith("]]"):
        body = " ".join(stripped[4:-2].split())
        return body in ("...", "…", "unchanged", "omitted")
    if stripped.startswith("/*") and stripped.endswith("*/"):
        inner = stripped[2:-2]
        cleaned_lines = [ln.strip().lstrip("*").strip() for ln in inner.splitlines()]
        body = " ".join(part for part in cleaned_lines if part)
        return body in ("...", "…")
    return False


def _matches_truncation(text: str, *, is_comment: bool) -> bool:
    if is_comment and _is_bare_ellipsis_comment(text):
        return True
    return any(pattern.search(text) is not None for pattern in _TRUNCATION_PATTERNS)


def _normalize_text(text: str) -> str:
    return " ".join(text.split()).lower()


def _extract_candidates(tree: Tree, source_bytes: bytes, language: str) -> list[tuple[int, str, bool]]:
    candidates: list[tuple[int, str, bool]] = [
        (line, text, True) for line, text, _ in extract_comments(tree, source_bytes)
    ]
    if language == "python":
        for node in walk_nodes(tree.root_node):
            if node.type == "expression_statement" and len(node.named_children) == 1:
                child = node.named_children[0]
                if child.type == "string":
                    candidates.append((node_line(child), node_text(child, source_bytes), False))
    return candidates


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


class LazyTruncationRule:
    """ZL001: Blocks newly added comments or standalone strings acting as lazy truncation placeholders."""

    rule_id: str = "ZL001"
    name: str = "LAZY_TRUNCATION"

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree: Tree,
        after_tree: Tree,
        language: str,
        config: Config,
    ) -> list[Violation]:
        before_bytes = before_source.encode("utf-8", errors="replace")
        after_bytes = after_source.encode("utf-8", errors="replace")

        before_cands = _extract_candidates(before_tree, before_bytes, language)
        after_cands = _extract_candidates(after_tree, after_bytes, language)

        before_counts: Counter[tuple[str, bool]] = Counter(
            (_normalize_text(text), is_comment) for _, text, is_comment in before_cands
        )
        before_exact: Counter[tuple[int, str, bool]] = Counter(
            (line, _normalize_text(text), is_comment) for line, text, is_comment in before_cands
        )

        # Pass 1: preserve identical pre-existing lines first so moved/duplicated lines stay accurate.
        unmatched: list[tuple[int, str, bool]] = []
        for line, text, is_comment in after_cands:
            norm = _normalize_text(text)
            exact_key = (line, norm, is_comment)
            if before_exact[exact_key] > 0 and before_counts[(norm, is_comment)] > 0:
                before_exact[exact_key] -= 1
                before_counts[(norm, is_comment)] -= 1
            else:
                unmatched.append((line, text, is_comment))

        # Pass 2: consume remaining pre-existing occurrences that shifted lines.
        newly_added: list[tuple[int, str, bool]] = []
        for line, text, is_comment in unmatched:
            key = (_normalize_text(text), is_comment)
            if before_counts[key] > 0:
                before_counts[key] -= 1
            else:
                newly_added.append((line, text, is_comment))

        severity = _active_severity(config, self.rule_id)
        violations: list[Violation] = []
        for line, text, is_comment in newly_added:
            if not _matches_truncation(text, is_comment=is_comment):
                continue
            snippet = get_line_snippet(after_source, line)
            preview = " ".join(text.split())
            if len(preview) > 80:
                preview = preview[:77] + "..."
            violations.append(
                Violation(
                    rule=self.rule_id,
                    name=self.name,
                    severity=severity,
                    file="",
                    line=line,
                    symbol="",
                    message=f"Lazy truncation placeholder added: {preview}",
                    fix_hint="Replace the truncation placeholder with the complete, real implementation.",
                    snippet=snippet,
                )
            )
        return violations
