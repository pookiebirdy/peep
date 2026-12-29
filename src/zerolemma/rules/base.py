# base.py — Python 3.11+, ZeroLemma Gate. Violation, FeatureVector, FileChange, CheckResult dataclasses and Rule protocol.

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from tree_sitter import Tree

    from zerolemma.config import Config

Severity = Literal["error", "warn", "off"]
ActiveSeverity = Literal["error", "warn"]
GateStatus = Literal["BLOCKED", "CLEAN"]
GateVerdict = Literal["BLOCKED", "WARN", "CLEAN"]


@dataclass(slots=True)
class FeatureVector:
    """Deterministic numeric telemetry extracted from an AST comparison."""

    line_drop_ratio: float = 0.0
    symbol_loss_count: int = 0
    moves_detected: int = 0
    max_complexity_drop_ratio: float = 0.0
    guard_loss_count: int = 0
    syntax_errors: int = 0

    def to_dict(self) -> dict[str, int | float]:
        return {
            "line_drop_ratio": round(self.line_drop_ratio, 4),
            "symbol_loss_count": self.symbol_loss_count,
            "moves_detected": self.moves_detected,
            "max_complexity_drop_ratio": round(self.max_complexity_drop_ratio, 4),
            "guard_loss_count": self.guard_loss_count,
            "syntax_errors": self.syntax_errors,
        }


@dataclass(slots=True)
class BlastRadius:
    """Repo-wide caller impact and block-level edit telemetry for an AST check."""

    impacted_files: list[str] = field(default_factory=list)
    broken_callers: list[dict[str, Any]] = field(default_factory=list)
    downstream_callees: list[str] = field(default_factory=list)
    edited_blocks: list[dict[str, Any]] = field(default_factory=list)
    deleted_blocks: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "impacted_files": self.impacted_files,
            "broken_callers": self.broken_callers,
            "downstream_callees": self.downstream_callees,
            "edited_blocks": self.edited_blocks,
            "deleted_blocks": self.deleted_blocks,
        }


@dataclass(frozen=True, slots=True)
class FileChange:
    """Single before/after file pair inside a multi-file batch transaction."""

    file_path: str
    before_source: str
    after_source: str
    language: str | None = None


@dataclass(frozen=True, slots=True)
class Violation:
    """Single deterministic sabotage finding emitted by an AST rule."""

    rule: str
    name: str
    severity: ActiveSeverity
    file: str
    line: int
    symbol: str = ""
    message: str = ""
    fix_hint: str = ""
    snippet: str = ""

    def with_file(self, file_path: str) -> Violation:
        if self.file == file_path:
            return self
        return Violation(
            rule=self.rule,
            name=self.name,
            severity=self.severity,
            file=file_path,
            line=self.line,
            symbol=self.symbol,
            message=self.message,
            fix_hint=self.fix_hint,
            snippet=self.snippet,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "name": self.name,
            "severity": self.severity,
            "file": self.file,
            "line": self.line,
            "symbol": self.symbol,
            "message": self.message,
            "fix_hint": self.fix_hint,
            "snippet": self.snippet,
        }


@dataclass(slots=True)
class CheckResult:
    """Aggregated result for checking one file before vs. after an edit."""

    file: str
    language: str | None
    violations: list[Violation] = field(default_factory=list)
    elapsed_ms: float = 0.0
    skipped: bool = False
    skip_reason: str = ""
    feature_vector: FeatureVector = field(default_factory=FeatureVector)
    blast_radius: BlastRadius = field(default_factory=BlastRadius)

    @property
    def has_errors(self) -> bool:
        return any(v.severity == "error" for v in self.violations)

    @property
    def has_warnings(self) -> bool:
        return any(v.severity == "warn" for v in self.violations)

    @property
    def status(self) -> GateStatus:
        return "BLOCKED" if self.has_errors else "CLEAN"

    @property
    def verdict(self) -> GateVerdict:
        if self.has_errors:
            return "BLOCKED"
        if self.has_warnings:
            return "WARN"
        return "CLEAN"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "verdict": self.verdict,
            "file": self.file,
            "language": self.language,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "skipped": self.skipped,
            "skip_reason": self.skip_reason,
            "feature_vector": self.feature_vector.to_dict(),
            "blast_radius": self.blast_radius.to_dict(),
            "violations": [v.to_dict() for v in self.violations],
        }


@runtime_checkable
class Rule(Protocol):
    """Pluggable Tree-sitter AST sabotage rule interface."""

    rule_id: str
    name: str

    def check(
        self,
        before_source: str,
        after_source: str,
        before_tree: Tree,
        after_tree: Tree,
        language: str,
        config: Config,
    ) -> list[Violation]: ...
