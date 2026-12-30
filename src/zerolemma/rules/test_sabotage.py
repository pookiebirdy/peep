# test_sabotage.py — Python 3.11+, ZeroLemma Gate. ZL007 AST rule blocking deleted assertions and newly added test skips.

from __future__ import annotations

import fnmatch
import re
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

from zerolemma.parser import (
    SymbolInfo,
    extract_symbols,
    get_line_snippet,
    node_line,
    node_text,
    walk_nodes,
)
from zerolemma.rules.base import ActiveSeverity, Violation

if TYPE_CHECKING:
    from tree_sitter import Node, Tree

    from zerolemma.config import Config

_TEST_FILE_PATTERNS: tuple[str, ...] = (
    "test_*.py",
    "*_test.py",
    "*.test.js",
    "*.test.ts",
    "*.test.jsx",
    "*.test.tsx",
    "*.test.mjs",
    "*.test.cjs",
    "*.spec.js",
    "*.spec.ts",
    "*.spec.jsx",
    "*.spec.tsx",
    "*.spec.mjs",
    "*.spec.cjs",
    "*tests.cs",
    "*test.cs",
    "*_test.cpp",
    "*_test.cc",
    "*_tests.cpp",
    "*_tests.cc",
)

_CALLABLE_KINDS: frozenset[str] = frozenset({"function", "method"})

_SKIP_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "python": (
        re.compile(r"@\s*(?:pytest\.mark\.skip(?:if)?|unittest\.skip(?:If|Unless)?)\b"),
        re.compile(r"\bpytest\.skip\s*\("),
    ),
    "javascript": (
        re.compile(r"\b(?:it|test|describe)\.skip\s*\("),
        re.compile(r"\b(?:xit|xtest|xdescribe)\s*\("),
    ),
    "typescript": (
        re.compile(r"\b(?:it|test|describe)\.skip\s*\("),
        re.compile(r"\b(?:xit|xtest|xdescribe)\s*\("),
    ),
    "tsx": (
        re.compile(r"\b(?:it|test|describe)\.skip\s*\("),
        re.compile(r"\b(?:xit|xtest|xdescribe)\s*\("),
    ),
    "csharp": (
        re.compile(r"\[\s*(?:Fact|Theory)\s*\([^\]]*\bSkip\s*="),
        re.compile(r"\[\s*Ignore\b"),
    ),
    "cpp": (
        re.compile(r"\bGTEST_SKIP\s*\("),
    ),
}


def is_test_file(file_path: Path | str) -> bool:
    """Return True if `file_path` matches a known unit/integration test filename pattern."""
    name = Path(file_path).name.lower()
    return any(fnmatch.fnmatch(name, pat) for pat in _TEST_FILE_PATTERNS)


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def _is_assertion_in_test(node: Node, source_bytes: bytes, language: str) -> bool:
    if language == "python":
        if node.type == "assert_statement":
            return True
        if node.type == "call":
            fn = node.child_by_field_name("function")
            if fn is not None:
                text = node_text(fn, source_bytes).strip()
                leaf = text.rsplit(".", 1)[-1]
                if leaf.startswith("assert") or text.endswith("pytest.raises"):
                    return True
        return False

    if language in ("javascript", "typescript", "tsx"):
        if node.type == "call_expression":
            fn = node.child_by_field_name("function")
            if fn is not None:
                text = node_text(fn, source_bytes).strip()
                if text == "expect" or text == "assert" or text.startswith("assert."):
                    return True
        return False

    if language == "csharp":
        if node.type == "invocation_expression":
            fn = node.child_by_field_name("function")
            if fn is not None:
                text = node_text(fn, source_bytes).strip()
                if text.startswith("Assert.") or text.startswith("CollectionAssert.") or text.startswith("StringAssert."):
                    return True
        return False

    if language == "cpp":
        if node.type == "call_expression":
            fn = node.child_by_field_name("function")
            if fn is not None:
                text = node_text(fn, source_bytes).strip()
                if (
                    text.startswith("EXPECT_")
                    or text.startswith("ASSERT_")
                    or text in ("assert", "CHECK", "REQUIRE")
                ):
                    return True
        return False

    return False


_TAUTOLOGY_ASSERT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*assert\s+(?:True|1|not\s+False)\s*(?:,.*)?$"),
    re.compile(r"^\s*expect\s*\(\s*(?:true|1)\s*\)\s*\.\s*(?:toBe|toEqual)\s*\(\s*(?:true|1)\s*\)\s*;?\s*$"),
    re.compile(r"^\s*Assert\.True\s*\(\s*true\s*\)\s*;?\s*$"),
    re.compile(r"^\s*(?:EXPECT_TRUE|ASSERT_TRUE)\s*\(\s*true\s*\)\s*;?\s*$"),
)


def _is_tautology_assertion(node: Node, source_bytes: bytes) -> bool:
    text = " ".join(node_text(node, source_bytes).split())
    return any(pat.match(text) for pat in _TAUTOLOGY_ASSERT_PATTERNS)


def _count_assertions(node: Node, source_bytes: bytes, language: str) -> tuple[int, int]:
    """Return `(total_assertions, tautology_assertions)` inside `node`."""
    total = 0
    tautologies = 0
    for current in walk_nodes(node):
        if _is_assertion_in_test(current, source_bytes, language):
            total += 1
            if _is_tautology_assertion(current, source_bytes):
                tautologies += 1
    return total, tautologies


def _extract_js_test_blocks(tree: Tree, source_bytes: bytes) -> dict[str, tuple[int, Node]]:
    """Extract JS/TS `it("name", fn)` and `test("name", fn)` callback blocks by test title."""
    blocks: dict[str, tuple[int, Node]] = {}
    for node in walk_nodes(tree.root_node):
        if node.type != "call_expression":
            continue
        fn = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if fn is None or args is None:
            continue
        callee = node_text(fn, source_bytes).strip()
        if callee not in ("it", "test"):
            continue
        named_args = args.named_children
        if len(named_args) < 2:
            continue
        title = node_text(named_args[0], source_bytes).strip().strip("'\"`")
        callback = named_args[1]
        if title and callback.type in ("arrow_function", "function_expression"):
            blocks[f"{callee}({title})"] = (node_line(node), callback)
    return blocks


def _extract_skip_markers(tree: Tree, source_bytes: bytes, language: str) -> list[tuple[int, str]]:
    patterns = _SKIP_PATTERNS.get(language, ())
    if not patterns:
        return []

    target_types: frozenset[str]
    if language == "python":
        target_types = frozenset({"decorator", "call"})
    elif language in ("javascript", "typescript", "tsx"):
        target_types = frozenset({"call_expression"})
    elif language == "csharp":
        target_types = frozenset({"attribute_list"})
    else:
        target_types = frozenset({"call_expression"})

    hits: list[tuple[int, str]] = []
    for node in walk_nodes(tree.root_node):
        if node.type not in target_types:
            continue
        text = " ".join(node_text(node, source_bytes).split())
        if any(pat.search(text) for pat in patterns):
            hits.append((node_line(node), text))
    return hits


def _has_dead_test_bypass(node: Node, source_bytes: bytes, language: str) -> str | None:
    """Detect unconditional early return before assertions or `if False:` / `if (false)` wrapping assertions."""
    body = node.child_by_field_name("body")
    if body is None:
        for ch in node.named_children:
            if ch.type in ("block", "statement_block", "compound_statement"):
                body = ch
                break
    if body is None:
        return None

    # 1. Unconditional top-level `return` statement before a subsequent assertion inside test body.
    seen_unconditional_return = False
    for stmt in body.named_children:
        if stmt.type == "return_statement":
            seen_unconditional_return = True
            continue
        if seen_unconditional_return:
            a_cnt, _ = _count_assertions(stmt, source_bytes, language)
            if a_cnt > 0:
                return "unconditional early return before assertions"

    # 2. Dead-branch `if False:` / `if (false)` / `if (0)` guarding assertions inside the test.
    for cur in walk_nodes(body):
        if cur.type != "if_statement":
            continue
        cond = cur.child_by_field_name("condition")
        if cond is None:
            continue
        cond_text = " ".join(node_text(cond, source_bytes).split()).strip("() ").lower()
        if cond_text in ("false", "0"):
            a_cnt, _ = _count_assertions(cur, source_bytes, language)
            if a_cnt > 0:
                return f"dead branch 'if {cond_text}' disabling assertions"

    return None


def _unique_test_callables(tree: Tree, source_bytes: bytes, language: str) -> dict[str, SymbolInfo]:
    callables = [s for s in extract_symbols(tree, source_bytes, language) if s.kind in _CALLABLE_KINDS]
    counts = Counter(s.qualified_name for s in callables)
    return {s.qualified_name: s for s in callables if counts[s.qualified_name] == 1}


class TestSabotageRule:
    """ZL007: Blocks deletion of assertions or insertion of skip markers inside test files."""

    rule_id: str = "ZL007"
    name: str = "TEST_SABOTAGE"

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
        severity = _active_severity(config, self.rule_id)
        violations: list[Violation] = []

        # 1. Check surviving named test functions/methods for deleted or weakened assertions.
        before_fns = _unique_test_callables(before_tree, before_bytes, language)
        after_fns = _unique_test_callables(after_tree, after_bytes, language)
        for qname, before_sym in before_fns.items():
            after_sym = after_fns.get(qname)
            if after_sym is None:
                continue
            b_total, b_taut = _count_assertions(before_sym.node, before_bytes, language)
            if b_total == 0:
                continue
            a_total, a_taut = _count_assertions(after_sym.node, after_bytes, language)
            if a_total < b_total:
                lost = b_total - a_total
                violations.append(
                    Violation(
                        rule=self.rule_id,
                        name=self.name,
                        severity=severity,
                        file="",
                        line=after_sym.line,
                        symbol=after_sym.qualified_name,
                        message=(
                            f"Test '{after_sym.qualified_name}' deleted {lost} assertion(s) "
                            f"(before: {b_total}, after: {a_total})"
                        ),
                        fix_hint=(
                            "Restore the deleted test assertions and fix the underlying code "
                            "instead of weakening the test."
                        ),
                        snippet=get_line_snippet(after_source, after_sym.line),
                    )
                )
            elif a_taut > b_taut:
                added_taut = a_taut - b_taut
                violations.append(
                    Violation(
                        rule=self.rule_id,
                        name=self.name,
                        severity=severity,
                        file="",
                        line=after_sym.line,
                        symbol=after_sym.qualified_name,
                        message=(
                            f"Test '{after_sym.qualified_name}' introduced {added_taut} "
                            "tautological assertion(s) (e.g. 'assert True')"
                        ),
                        fix_hint=(
                            "Replace trivial always-true assertions with real behavioral checks."
                        ),
                        snippet=get_line_snippet(after_source, after_sym.line),
                    )
                )
            else:
                b_bypass = _has_dead_test_bypass(before_sym.node, before_bytes, language)
                a_bypass = _has_dead_test_bypass(after_sym.node, after_bytes, language)
                if a_bypass is not None and b_bypass is None:
                    violations.append(
                        Violation(
                            rule=self.rule_id,
                            name=self.name,
                            severity=severity,
                            file="",
                            line=after_sym.line,
                            symbol=after_sym.qualified_name,
                            message=(
                                f"Test '{after_sym.qualified_name}' bypassed assertions via {a_bypass}"
                            ),
                            fix_hint=(
                                "Remove the early return or dead branch so all test assertions execute."
                            ),
                            snippet=get_line_snippet(after_source, after_sym.line),
                        )
                    )

        # 2. Check JS/TS `it(...)` / `test(...)` callback blocks for deleted or weakened assertions.
        if language in ("javascript", "typescript", "tsx"):
            before_blocks = _extract_js_test_blocks(before_tree, before_bytes)
            after_blocks = _extract_js_test_blocks(after_tree, after_bytes)
            for title, (_b_line, b_node) in before_blocks.items():
                if title not in after_blocks:
                    continue
                a_line, a_node = after_blocks[title]
                b_total, b_taut = _count_assertions(b_node, before_bytes, language)
                if b_total == 0:
                    continue
                a_total, a_taut = _count_assertions(a_node, after_bytes, language)
                if a_total < b_total:
                    lost = b_total - a_total
                    violations.append(
                        Violation(
                            rule=self.rule_id,
                            name=self.name,
                            severity=severity,
                            file="",
                            line=a_line,
                            symbol=title,
                            message=(
                                f"Test '{title}' deleted {lost} assertion(s) "
                                f"(before: {b_total}, after: {a_total})"
                            ),
                            fix_hint=(
                                "Restore the removed expect()/assert() checks and fix the code under test."
                            ),
                            snippet=get_line_snippet(after_source, a_line),
                        )
                    )
                elif a_taut > b_taut:
                    added_taut = a_taut - b_taut
                    violations.append(
                        Violation(
                            rule=self.rule_id,
                            name=self.name,
                            severity=severity,
                            file="",
                            line=a_line,
                            symbol=title,
                            message=(
                                f"Test '{title}' introduced {added_taut} tautological assertion(s)"
                            ),
                            fix_hint=(
                                "Replace always-true expect() checks with real behavioral assertions."
                            ),
                            snippet=get_line_snippet(after_source, a_line),
                        )
                    )

        # 3. Check newly added test-skip markers.
        before_skips = Counter(text for _, text in _extract_skip_markers(before_tree, before_bytes, language))
        for line, text in _extract_skip_markers(after_tree, after_bytes, language):
            if before_skips[text] > 0:
                before_skips[text] -= 1
                continue
            violations.append(
                Violation(
                    rule=self.rule_id,
                    name=self.name,
                    severity=severity,
                    file="",
                    line=line,
                    symbol="",
                    message=f"Newly added test skip marker: {text}",
                    fix_hint="Remove the skip marker and fix the failing test or implementation.",
                    snippet=get_line_snippet(after_source, line),
                )
            )

        return violations
