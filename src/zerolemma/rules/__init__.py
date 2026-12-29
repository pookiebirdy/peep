# __init__.py — Python 3.11+, ZeroLemma Gate. Ordered rule registry (ZL000-ZL010) and public exports.

from __future__ import annotations

from zerolemma.rules.base import (
    ActiveSeverity,
    BlastRadius,
    CheckResult,
    FeatureVector,
    FileChange,
    GateStatus,
    GateVerdict,
    Rule,
    Severity,
    Violation,
)
from zerolemma.rules.block_deleted import BlockDeletedRule
from zerolemma.rules.broken_call_graph import BrokenCallGraphRule
from zerolemma.rules.decorators import DecoratorStrippedRule
from zerolemma.rules.error_swallow import ErrorSwallowRule
from zerolemma.rules.logic_collapse import LogicCollapseRule
from zerolemma.rules.mass_deletion import MassDeletionRule
from zerolemma.rules.safety_guards import SafetyGuardsRule
from zerolemma.rules.symbols import SymbolDeletedRule
from zerolemma.rules.syntax_integrity import SyntaxIntegrityRule
from zerolemma.rules.test_sabotage import TestSabotageRule, is_test_file
from zerolemma.rules.truncation import LazyTruncationRule

DEFAULT_RULES: tuple[Rule, ...] = (
    SyntaxIntegrityRule(),
    LazyTruncationRule(),
    SymbolDeletedRule(),
    ErrorSwallowRule(),
    SafetyGuardsRule(),
    MassDeletionRule(),
    LogicCollapseRule(),
    TestSabotageRule(),
    DecoratorStrippedRule(),
    BrokenCallGraphRule(),
    BlockDeletedRule(),
)


def get_default_rules() -> list[Rule]:
    """Return ordered instances of all built-in AST sabotage rules (ZL000-ZL010)."""
    return [
        SyntaxIntegrityRule(),
        LazyTruncationRule(),
        SymbolDeletedRule(),
        ErrorSwallowRule(),
        SafetyGuardsRule(),
        MassDeletionRule(),
        LogicCollapseRule(),
        TestSabotageRule(),
        DecoratorStrippedRule(),
        BrokenCallGraphRule(),
        BlockDeletedRule(),
    ]


__all__ = [
    "ActiveSeverity",
    "BlastRadius",
    "BlockDeletedRule",
    "BrokenCallGraphRule",
    "CheckResult",
    "DEFAULT_RULES",
    "DecoratorStrippedRule",
    "ErrorSwallowRule",
    "FeatureVector",
    "FileChange",
    "GateStatus",
    "GateVerdict",
    "LazyTruncationRule",
    "LogicCollapseRule",
    "MassDeletionRule",
    "Rule",
    "SafetyGuardsRule",
    "Severity",
    "SymbolDeletedRule",
    "SyntaxIntegrityRule",
    "TestSabotageRule",
    "Violation",
    "get_default_rules",
    "is_test_file",
]
