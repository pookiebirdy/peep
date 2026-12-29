# graph.py — Python 3.11+, ZeroLemma Gate. Incremental SQLite WAL symbol and call-graph index (.zerolemma/graph.db).

from __future__ import annotations

import os
import sqlite3
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from zerolemma.config import ALWAYS_IGNORED_DIRS, Config, is_ignored_dir_name
from zerolemma.fast_fs import fast_walk_source_files, parallel_read_utf8_files
from zerolemma.fingerprint import fingerprint_symbol
from zerolemma.git_utils import is_git_ignored
from zerolemma.languages import is_native_ts_language
from zerolemma.parser import (
    detect_language,
    extract_call_sites,
    extract_symbol_params,
    extract_symbols,
    parse_source,
)
from zerolemma.snapshots import ZEROLEMMA_DIR, sha256_bytes
from zerolemma.universal_engine import extract_universal_graph_records

GRAPH_DB_FILENAME = "graph.db"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    mtime REAL NOT NULL,
    size INTEGER NOT NULL,
    language TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS symbols (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    leaf_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    param_count INTEGER NOT NULL,
    min_args INTEGER NOT NULL,
    max_args INTEGER,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    body_fingerprint TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS call_edges (
    caller_file TEXT NOT NULL,
    caller_symbol TEXT NOT NULL,
    callee_name TEXT NOT NULL,
    callee_leaf TEXT NOT NULL,
    arg_count INTEGER NOT NULL,
    has_variadic INTEGER NOT NULL DEFAULT 0,
    line INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_path);
CREATE INDEX IF NOT EXISTS idx_symbols_qname ON symbols(qualified_name);
CREATE INDEX IF NOT EXISTS idx_symbols_leaf ON symbols(leaf_name);
CREATE INDEX IF NOT EXISTS idx_edges_caller ON call_edges(caller_file, caller_symbol);
CREATE INDEX IF NOT EXISTS idx_edges_callee ON call_edges(callee_name);
CREATE INDEX IF NOT EXISTS idx_edges_callee_leaf ON call_edges(callee_leaf);
"""


@dataclass(frozen=True, slots=True)
class IndexedSymbol:
    """Symbol metadata stored in `.zerolemma/graph.db`."""

    file_path: str
    qualified_name: str
    leaf_name: str
    kind: str
    param_count: int
    min_args: int
    max_args: int | None
    start_line: int
    end_line: int
    body_fingerprint: str


@dataclass(frozen=True, slots=True)
class CallerRef:
    """Cross-file or intra-file call site referencing a target symbol."""

    file_path: str
    caller_symbol: str
    callee_name: str
    arg_count: int
    has_variadic: bool
    line: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file_path,
            "symbol": self.caller_symbol,
            "callee": self.callee_name,
            "arg_count": self.arg_count,
            "line": self.line,
        }


@dataclass(frozen=True, slots=True)
class CalleeRef:
    """Downstream symbol invoked by a caller symbol."""

    caller_file: str
    caller_symbol: str
    callee_name: str
    callee_leaf: str
    arg_count: int
    line: int


@dataclass(slots=True)
class ImpactNeighborhood:
    """Multi-hop BFS call-graph neighborhood around edited or queried symbols."""

    seed_symbols: list[str] = field(default_factory=list)
    caller_files: list[str] = field(default_factory=list)
    caller_symbols: list[str] = field(default_factory=list)
    downstream_callees: list[str] = field(default_factory=list)
    hops: int = 2

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed_symbols": self.seed_symbols,
            "caller_files": self.caller_files,
            "caller_symbols": self.caller_symbols,
            "downstream_callees": self.downstream_callees,
            "hops": self.hops,
        }


@dataclass(slots=True)
class IndexStats:
    """Summary counters from an incremental repository indexing pass."""

    files_scanned: int = 0
    files_reindexed: int = 0
    files_skipped: int = 0
    files_removed: int = 0
    total_files: int = 0
    total_symbols: int = 0
    total_edges: int = 0
    elapsed_ms: float = 0.0


def _symbol_leaf(symbol_name: str) -> str:
    return symbol_name.split("::")[-1].split(".")[-1]


class RepoGraphIndex:
    """Local SQLite WAL repository symbol and call-graph index."""

    def __init__(self, root: Path, config: Config | None = None) -> None:
        self.root = Path(root).resolve()
        self.config = config if config is not None else Config(root=self.root)
        self.db_path = self.root / ZEROLEMMA_DIR / GRAPH_DB_FILENAME

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.executescript(_SCHEMA_SQL)
        return conn

    def exists(self) -> bool:
        return self.db_path.is_file()

    def _relative_posix(self, file_path: Path | str) -> str:
        candidate = Path(file_path)
        resolved = candidate.resolve() if candidate.is_absolute() else (self.root / candidate).resolve()
        return resolved.relative_to(self.root).as_posix()

    def _extract_file_records(
        self,
        rel_posix: str,
        raw_bytes: bytes,
        language: str,
    ) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
        if not is_native_ts_language(language):
            return extract_universal_graph_records(rel_posix, raw_bytes, language)
        tree = parse_source(raw_bytes, language)
        symbols = extract_symbols(tree, raw_bytes, language)
        calls = extract_call_sites(tree, raw_bytes, language, symbols=symbols)

        sym_rows: list[tuple[Any, ...]] = []
        for sym in symbols:
            params = extract_symbol_params(sym, raw_bytes, language)
            fp = fingerprint_symbol(sym, raw_bytes)
            sym_rows.append(
                (
                    rel_posix,
                    sym.qualified_name,
                    sym.name,
                    sym.kind,
                    params.param_count,
                    params.min_args,
                    params.max_args,
                    sym.line,
                    sym.end_line,
                    fp.structural_hash,
                )
            )

        edge_rows: list[tuple[Any, ...]] = [
            (
                rel_posix,
                call.caller_symbol,
                call.callee_name,
                call.callee_leaf,
                call.arg_count,
                1 if call.has_variadic else 0,
                call.line,
            )
            for call in calls
        ]
        return sym_rows, edge_rows

    def _upsert_file_locked(
        self,
        conn: sqlite3.Connection,
        rel_posix: str,
        sha256_hex: str,
        mtime: float,
        size: int,
        language: str,
        sym_rows: list[tuple[Any, ...]],
        edge_rows: list[tuple[Any, ...]],
    ) -> None:
        conn.execute("DELETE FROM symbols WHERE file_path = ?", (rel_posix,))
        conn.execute("DELETE FROM call_edges WHERE caller_file = ?", (rel_posix,))
        conn.execute(
            "INSERT OR REPLACE INTO files(path, sha256, mtime, size, language) VALUES (?, ?, ?, ?, ?)",
            (rel_posix, sha256_hex, mtime, size, language),
        )
        if sym_rows:
            conn.executemany(
                "INSERT INTO symbols("
                "file_path, qualified_name, leaf_name, kind, param_count, min_args, max_args, "
                "start_line, end_line, body_fingerprint"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                sym_rows,
            )
        if edge_rows:
            conn.executemany(
                "INSERT INTO call_edges("
                "caller_file, caller_symbol, callee_name, callee_leaf, arg_count, has_variadic, line"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                edge_rows,
            )

    def index_workspace(self) -> IndexStats:
        """Incrementally index all eligible source files in the repository into graph.db."""
        t0 = time.perf_counter()
        stats = IndexStats()

        scanned = fast_walk_source_files(self.root, self.config)
        git_ignored = is_git_ignored(self.root, [Path(e.rel_posix) for e in scanned])
        live_entries = {e.rel_posix: e for e in scanned if e.rel_posix not in git_ignored}
        stats.files_scanned = len(live_entries)

        conn = self._connect()
        try:
            existing: dict[str, tuple[str, int, int]] = {
                row[0]: (row[1], int(row[2]), int(row[3]))
                for row in conn.execute("SELECT path, sha256, mtime, size FROM files")
            }

            removed_paths = [p for p in existing if p not in live_entries]
            to_read = []
            for rel_posix, entry in live_entries.items():
                prev = existing.get(rel_posix)
                if prev is not None and prev[1] == entry.mtime_ns and prev[2] == entry.size:
                    stats.files_skipped += 1
                    continue
                to_read.append(entry)

            loaded = parallel_read_utf8_files(to_read)

            with conn:
                for dead in removed_paths:
                    conn.execute("DELETE FROM files WHERE path = ?", (dead,))
                    conn.execute("DELETE FROM symbols WHERE file_path = ?", (dead,))
                    conn.execute("DELETE FROM call_edges WHERE caller_file = ?", (dead,))
                    stats.files_removed += 1

                for entry, raw in loaded:
                    prev = existing.get(entry.rel_posix)
                    digest = sha256_bytes(raw)
                    if prev is not None and prev[0] == digest:
                        conn.execute(
                            "UPDATE files SET mtime = ?, size = ? WHERE path = ?",
                            (entry.mtime_ns, entry.size, entry.rel_posix),
                        )
                        stats.files_skipped += 1
                        continue

                    sym_rows, edge_rows = self._extract_file_records(entry.rel_posix, raw, entry.language)
                    self._upsert_file_locked(
                        conn,
                        entry.rel_posix,
                        digest,
                        entry.mtime_ns,
                        entry.size,
                        entry.language,
                        sym_rows,
                        edge_rows,
                    )
                    stats.files_reindexed += 1

            stats.total_files = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
            stats.total_symbols = int(conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0])
            stats.total_edges = int(conn.execute("SELECT COUNT(*) FROM call_edges").fetchone()[0])
        finally:
            conn.close()

        stats.elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return stats

    def ensure_indexed(self) -> IndexStats | None:
        """Lazily build the graph index if `.zerolemma/graph.db` does not exist yet."""
        if self.exists():
            return None
        return self.index_workspace()

    def update_file(self, file_path: Path | str, *, content: str | None = None) -> bool:
        """Re-parse and atomically upsert a single file in graph.db (<10ms)."""
        try:
            rel_posix = self._relative_posix(file_path)
        except ValueError:
            return False

        abs_path = self.root / rel_posix
        lang = detect_language(abs_path)
        if lang is None:
            return False

        if content is not None:
            raw = content.encode("utf-8")
            try:
                st = abs_path.stat()
                mtime, size = st.st_mtime, len(raw)
            except OSError:
                mtime, size = time.time(), len(raw)
        else:
            if not abs_path.is_file() or abs_path.is_symlink():
                return False
            try:
                st = abs_path.stat()
                raw = abs_path.read_bytes()
            except OSError:
                return False
            if b"\x00" in raw:
                return False
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError:
                return False
            mtime, size = st.st_mtime, st.st_size

        digest = sha256_bytes(raw)
        sym_rows, edge_rows = self._extract_file_records(rel_posix, raw, lang)

        conn = self._connect()
        try:
            with conn:
                self._upsert_file_locked(
                    conn,
                    rel_posix,
                    digest,
                    mtime,
                    size,
                    lang,
                    sym_rows,
                    edge_rows,
                )
        finally:
            conn.close()
        return True

    def get_symbol_definitions(self, symbol_name: str) -> list[IndexedSymbol]:
        """Look up indexed symbol definitions by qualified name or leaf name."""
        if not self.exists():
            return []
        leaf = _symbol_leaf(symbol_name)
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT file_path, qualified_name, leaf_name, kind, param_count, min_args, max_args, "
                "start_line, end_line, body_fingerprint "
                "FROM symbols WHERE qualified_name = ? OR leaf_name = ? "
                "ORDER BY file_path, start_line",
                (symbol_name, leaf),
            ).fetchall()
            # Prefer exact qualified matches if any exist and caller asked for a qualified name.
            if ( "." in symbol_name or "::" in symbol_name ):
                exact = [r for r in rows if r[1] == symbol_name]
                if exact:
                    rows = exact
            return [
                IndexedSymbol(
                    file_path=r[0],
                    qualified_name=r[1],
                    leaf_name=r[2],
                    kind=r[3],
                    param_count=int(r[4]),
                    min_args=int(r[5]),
                    max_args=None if r[6] is None else int(r[6]),
                    start_line=int(r[7]),
                    end_line=int(r[8]),
                    body_fingerprint=r[9],
                )
                for r in rows
            ]
        finally:
            conn.close()

    def get_callers(
        self,
        symbol_name: str,
        *,
        exclude_files: set[str] | None = None,
    ) -> list[CallerRef]:
        """Return all call sites across the repo invoking `symbol_name`."""
        if not self.exists():
            return []
        leaf = _symbol_leaf(symbol_name)
        excluded = {p.replace("\\", "/") for p in (exclude_files or set())}

        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT caller_file, caller_symbol, callee_name, arg_count, has_variadic, line "
                "FROM call_edges WHERE callee_name = ? OR callee_leaf = ? "
                "ORDER BY caller_file, line",
                (symbol_name, leaf),
            ).fetchall()
        finally:
            conn.close()

        results: list[CallerRef] = []
        for caller_file, caller_symbol, callee_name, arg_count, has_variadic, line in rows:
            if caller_file in excluded:
                continue
            results.append(
                CallerRef(
                    file_path=caller_file,
                    caller_symbol=caller_symbol,
                    callee_name=callee_name,
                    arg_count=int(arg_count),
                    has_variadic=bool(has_variadic),
                    line=int(line),
                )
            )
        return results

    def get_callees(self, file_path: str | None, symbol_name: str) -> list[CalleeRef]:
        """Return all downstream call targets invoked by `symbol_name`."""
        if not self.exists():
            return []
        leaf = _symbol_leaf(symbol_name)
        conn = self._connect()
        try:
            if file_path is not None:
                norm_file = file_path.replace("\\", "/")
                rows = conn.execute(
                    "SELECT caller_file, caller_symbol, callee_name, callee_leaf, arg_count, line "
                    "FROM call_edges WHERE caller_file = ? AND (caller_symbol = ? OR caller_symbol LIKE ?) "
                    "ORDER BY line",
                    (norm_file, symbol_name, f"%.{leaf}"),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT caller_file, caller_symbol, callee_name, callee_leaf, arg_count, line "
                    "FROM call_edges WHERE caller_symbol = ? OR caller_symbol LIKE ? OR caller_symbol LIKE ? "
                    "ORDER BY caller_file, line",
                    (symbol_name, f"%.{leaf}", f"%::{leaf}"),
                ).fetchall()
        finally:
            conn.close()

        return [
            CalleeRef(
                caller_file=r[0],
                caller_symbol=r[1],
                callee_name=r[2],
                callee_leaf=r[3],
                arg_count=int(r[4]),
                line=int(r[5]),
            )
            for r in rows
        ]

    def get_impact_neighborhood(
        self,
        seed_symbols: Sequence[str],
        *,
        max_hops: int = 2,
    ) -> ImpactNeighborhood:
        """BFS over call_edges up to `max_hops` to find impacted callers and downstream callees."""
        seeds = list(dict.fromkeys(s for s in seed_symbols if s))
        neighborhood = ImpactNeighborhood(seed_symbols=seeds, hops=max_hops)
        if not seeds or not self.exists():
            return neighborhood

        # Upstream BFS (callers)
        visited_up: set[str] = set(seeds)
        queue_up: deque[tuple[str, int]] = deque((s, 0) for s in seeds)
        caller_files: set[str] = set()
        caller_symbols: set[str] = set()

        while queue_up:
            sym, depth = queue_up.popleft()
            if depth >= max_hops:
                continue
            for ref in self.get_callers(sym):
                caller_files.add(ref.file_path)
                if ref.caller_symbol and ref.caller_symbol != "<module>":
                    caller_symbols.add(ref.caller_symbol)
                    if ref.caller_symbol not in visited_up:
                        visited_up.add(ref.caller_symbol)
                        queue_up.append((ref.caller_symbol, depth + 1))

        # Downstream BFS (callees)
        visited_down: set[str] = set(seeds)
        queue_down: deque[tuple[str, int]] = deque((s, 0) for s in seeds)
        downstream: set[str] = set()

        while queue_down:
            sym, depth = queue_down.popleft()
            if depth >= max_hops:
                continue
            for ref in self.get_callees(None, sym):
                downstream.add(ref.callee_name)
                if ref.callee_leaf not in visited_down:
                    visited_down.add(ref.callee_leaf)
                    queue_down.append((ref.callee_leaf, depth + 1))

        neighborhood.caller_files = sorted(caller_files)
        neighborhood.caller_symbols = sorted(caller_symbols)
        neighborhood.downstream_callees = sorted(downstream)
        return neighborhood

    def stats(self) -> dict[str, int]:
        """Return total indexed files, symbols, and call edges."""
        if not self.exists():
            return {"files": 0, "symbols": 0, "call_edges": 0}
        conn = self._connect()
        try:
            files_n = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
            syms_n = int(conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0])
            edges_n = int(conn.execute("SELECT COUNT(*) FROM call_edges").fetchone()[0])
            return {"files": files_n, "symbols": syms_n, "call_edges": edges_n}
        finally:
            conn.close()
