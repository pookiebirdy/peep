# snapshots.py — Python 3.11+, ZeroLemma Gate. Workspace snapshots, timestamped quarantine, undo journal, and diff memory.

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zerolemma.config import ALWAYS_IGNORED_DIRS, Config, is_ignored_dir_name
from zerolemma.fast_fs import fast_walk_source_files, parallel_read_utf8_files
from zerolemma.git_utils import get_head_content, is_git_ignored, is_git_repo
from zerolemma.parser import detect_language

ZEROLEMMA_DIR = ".zerolemma"
SNAPSHOTS_SUBDIR = "snapshots"
SNAPSHOTS_DB_FILENAME = "snapshots.db"
QUARANTINE_SUBDIR = "quarantine"
JOURNAL_SUBDIR = "journal"
MEMORY_FILENAME = "memory.json"
JOURNAL_MAX_ENTRIES = 10
MEMORY_MAX_ENTRIES = 500
_ATOMIC_REPLACE_RETRIES = 3
_ATOMIC_REPLACE_DELAY_S = 0.02
_FRESH_MTIME_WINDOW_NS = 50_000_000  # 50ms safety guard for same-tick rapid writes

_SNAPSHOT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS snapshots (
    path TEXT PRIMARY KEY,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    content BLOB NOT NULL
);
"""


@dataclass(frozen=True, slots=True)
class JournalEntry:
    """Single historical snapshot entry inside `.zerolemma/journal/`."""

    index: int
    timestamp: str
    sha256: str
    size_bytes: int
    path: Path


def sha256_bytes(data: bytes) -> str:
    """Compute hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Compute hex SHA-256 digest of UTF-8 encoded text."""
    return sha256_bytes(text.encode("utf-8", errors="replace"))


def _read_text_exact(path: Path) -> str:
    """Read UTF-8 text preserving exact original line endings."""
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        return fh.read()


def _is_valid_utf8_source(path: Path, *, max_bytes: int = 512 * 1024) -> bool:
    """Return True if `path` is a regular, bounded-size, non-binary, UTF-8 text file."""
    if path.is_symlink() or not path.is_file():
        return False
    try:
        st = path.stat()
        if max_bytes > 0 and st.st_size > max_bytes:
            return False
        raw = path.read_bytes()
    except OSError:
        return False
    if b"\x00" in raw:
        return False
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write raw bytes atomically via temp-file replace with Windows lock fallback."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(data)

        last_err: OSError | None = None
        for attempt in range(_ATOMIC_REPLACE_RETRIES):
            try:
                os.replace(tmp_path, path)
                tmp_path = None
                return
            except PermissionError as exc:
                last_err = exc
                if attempt + 1 < _ATOMIC_REPLACE_RETRIES:
                    time.sleep(_ATOMIC_REPLACE_DELAY_S)

        try:
            with path.open("wb") as fh:
                fh.write(data)
            return
        except OSError:
            if last_err is not None:
                raise last_err
            raise
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _write_text_atomic(path: Path, text: str) -> None:
    """Write UTF-8 text preserving exact line endings via atomic temp-file replace."""
    _write_bytes_atomic(path, text.encode("utf-8"))


class SnapshotManager:
    """Manages clean snapshots, timestamped quarantine, undo journal, and diff memory under `.zerolemma/`."""

    def __init__(self, root: Path, config: Config | None = None) -> None:
        self.root = Path(root).resolve()
        self.config = config if config is not None else Config(root=self.root)
        self.state_dir = self.root / ZEROLEMMA_DIR
        self.snapshots_dir = self.state_dir / SNAPSHOTS_SUBDIR
        self.snapshots_db_path = self.state_dir / SNAPSHOTS_DB_FILENAME
        self.quarantine_dir = self.state_dir / QUARANTINE_SUBDIR
        self.journal_dir = self.state_dir / JOURNAL_SUBDIR
        self.memory_path = self.state_dir / MEMORY_FILENAME

    def _connect_db(self) -> sqlite3.Connection:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.snapshots_db_path), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        conn.execute("PRAGMA mmap_size=67108864;")
        conn.executescript(_SNAPSHOT_SCHEMA_SQL)
        return conn

    def relative_key(self, file_path: Path | str) -> Path:
        """Resolve `file_path` relative to `self.root`, rejecting paths outside the root."""
        candidate = Path(file_path)
        resolved = candidate.resolve() if candidate.is_absolute() else (self.root / candidate).resolve()
        try:
            rel = resolved.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"Path {file_path!r} escapes workspace root {self.root}") from exc
        if rel == Path("."):
            raise ValueError(f"Path {file_path!r} resolves to workspace root directory, not a file")
        return rel

    def snapshot_path_for(self, file_path: Path | str) -> Path:
        """Return the snapshot file path for `file_path`."""
        rel = self.relative_key(file_path)
        return self.snapshots_dir / rel

    def quarantine_path_for(
        self,
        file_path: Path | str,
        *,
        timestamp: str | None = None,
    ) -> Path:
        """Return a timestamped quarantine path under `.zerolemma/quarantine/`."""
        rel = self.relative_key(file_path)
        stamp = timestamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        candidate = self.quarantine_dir / rel.parent / f"{rel.name}.{stamp}.rejected"
        counter = 1
        while candidate.exists():
            candidate = self.quarantine_dir / rel.parent / f"{rel.name}.{stamp}_{counter}.rejected"
            counter += 1
        return candidate

    def latest_quarantine_for(self, file_path: Path | str) -> Path | None:
        """Return the most recently written quarantine file for `file_path`, or None."""
        try:
            rel = self.relative_key(file_path)
        except ValueError:
            return None
        qdir = self.quarantine_dir / rel.parent
        if not qdir.is_dir():
            return None
        prefix = f"{rel.name}."
        matches = [
            p
            for p in qdir.iterdir()
            if p.is_file() and p.name.startswith(prefix) and p.name.endswith(".rejected")
        ]
        if not matches:
            return None
        matches.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
        return matches[0]

    def has_snapshot(self, file_path: Path | str) -> bool:
        """Return True if a clean snapshot exists for `file_path` in snapshots.db (or legacy dir)."""
        try:
            rel = self.relative_key(file_path)
        except ValueError:
            return False
        if self.snapshots_db_path.is_file():
            try:
                conn = self._connect_db()
                try:
                    row = conn.execute(
                        "SELECT 1 FROM snapshots WHERE path = ? LIMIT 1",
                        (rel.as_posix(),),
                    ).fetchone()
                    if row is not None:
                        return True
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        return (self.snapshots_dir / rel).is_file()

    def get_snapshot(self, file_path: Path | str) -> str | None:
        """Read and return the stored snapshot text for `file_path` preserving exact line endings."""
        try:
            rel = self.relative_key(file_path)
        except ValueError:
            return None
        if self.snapshots_db_path.is_file():
            try:
                conn = self._connect_db()
                try:
                    row = conn.execute(
                        "SELECT content FROM snapshots WHERE path = ? LIMIT 1",
                        (rel.as_posix(),),
                    ).fetchone()
                    if row is not None:
                        return bytes(row[0]).decode("utf-8", errors="replace")
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        snap_path = self.snapshots_dir / rel
        if not snap_path.is_file():
            return None
        try:
            return _read_text_exact(snap_path)
        except OSError:
            return None

    def _journal_files_for(self, rel: Path) -> list[Path]:
        jdir = self.journal_dir / rel.parent
        if not jdir.is_dir():
            return []
        prefix = f"{rel.name}."
        entries = [
            p
            for p in jdir.iterdir()
            if p.is_file() and p.name.startswith(prefix) and p.name.endswith(".snap")
        ]
        # Sort newest first by embedded timestamp/name then mtime_ns.
        entries.sort(key=lambda p: (p.name, p.stat().st_mtime_ns), reverse=True)
        return entries

    def _push_journal(self, rel: Path, previous_bytes: bytes) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
        jdir = self.journal_dir / rel.parent
        candidate = jdir / f"{rel.name}.{stamp}.snap"
        seq = 1
        while candidate.exists():
            candidate = jdir / f"{rel.name}.{stamp}_{seq:02d}.snap"
            seq += 1
        _write_bytes_atomic(candidate, previous_bytes)

        # Prune oldest beyond rolling ring buffer limit.
        all_entries = self._journal_files_for(rel)
        for stale in all_entries[JOURNAL_MAX_ENTRIES:]:
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass
        return candidate

    def list_journal(self, file_path: Path | str) -> list[JournalEntry]:
        """List rolling historical clean snapshots for `file_path`, newest first."""
        rel = self.relative_key(file_path)
        files = self._journal_files_for(rel)
        result: list[JournalEntry] = []
        prefix = f"{rel.name}."
        for idx, entry_path in enumerate(files, start=1):
            try:
                raw = entry_path.read_bytes()
            except OSError:
                continue
            ts = entry_path.name[len(prefix) : -len(".snap")]
            result.append(
                JournalEntry(
                    index=idx,
                    timestamp=ts,
                    sha256=sha256_bytes(raw),
                    size_bytes=len(raw),
                    path=entry_path,
                )
            )
        return result

    def undo_file(self, file_path: Path | str, *, steps: int = 1) -> tuple[Path, JournalEntry] | None:
        """Atomically restore the Nth most recent snapshot from `.zerolemma/journal/`."""
        if steps < 1:
            raise ValueError("steps must be >= 1")
        rel = self.relative_key(file_path)
        target_path = self.root / rel
        if target_path.is_symlink():
            raise ValueError(f"Refusing to overwrite symlink: {target_path}")

        entries = self.list_journal(rel)
        if not entries or steps > len(entries):
            return None

        chosen = entries[steps - 1]
        restored_bytes = chosen.path.read_bytes()
        _write_bytes_atomic(target_path, restored_bytes)
        self.update_snapshot(
            rel,
            content=restored_bytes.decode("utf-8", errors="replace"),
            record_journal=False,
        )
        return (target_path, chosen)

    def update_snapshot(
        self,
        file_path: Path | str,
        content: str | None = None,
        *,
        record_journal: bool = True,
    ) -> Path:
        """Upsert clean snapshot into packed `.zerolemma/snapshots.db` (archiving prior version to journal)."""
        rel = self.relative_key(file_path)
        rel_posix = rel.as_posix()
        source_path = self.root / rel
        if content is None:
            new_bytes = source_path.read_bytes()
        else:
            new_bytes = content.encode("utf-8")

        try:
            st = source_path.stat()
            mtime_ns = st.st_mtime_ns
        except OSError:
            mtime_ns = time.time_ns()

        digest = sha256_bytes(new_bytes)
        conn = self._connect_db()
        try:
            row = conn.execute(
                "SELECT sha256, content FROM snapshots WHERE path = ? LIMIT 1",
                (rel_posix,),
            ).fetchone()
            if row is not None:
                if row[0] == digest:
                    with conn:
                        conn.execute(
                            "UPDATE snapshots SET mtime_ns = ?, size = ? WHERE path = ?",
                            (mtime_ns, len(new_bytes), rel_posix),
                        )
                    return self.snapshots_db_path
                if record_journal:
                    self._push_journal(rel, bytes(row[1]))

            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO snapshots(path, mtime_ns, size, sha256, content) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (rel_posix, mtime_ns, len(new_bytes), digest, sqlite3.Binary(new_bytes)),
                )
        finally:
            conn.close()
        return self.snapshots_db_path

    def snapshot_workspace(self, *, max_files: int = 2000) -> int:
        """Ultra-fast scandir + parallel-read + single-transaction SQLite WAL workspace snapshot."""
        scanned = fast_walk_source_files(self.root, self.config, max_files=max_files)
        git_ignored = is_git_ignored(self.root, [Path(e.rel_posix) for e in scanned])
        live_entries = [e for e in scanned if e.rel_posix not in git_ignored]
        live_keys = {e.rel_posix for e in live_entries}

        conn = self._connect_db()
        try:
            existing: dict[str, tuple[int, int, str]] = {
                row[0]: (int(row[1]), int(row[2]), row[3])
                for row in conn.execute("SELECT path, mtime_ns, size, sha256 FROM snapshots")
            }

            now_ns = time.time_ns()
            to_read = []
            unchanged_count = 0
            for entry in live_entries:
                prev = existing.get(entry.rel_posix)
                if (
                    prev is not None
                    and prev[0] == entry.mtime_ns
                    and prev[1] == entry.size
                    and (now_ns - entry.mtime_ns) > _FRESH_MTIME_WINDOW_NS
                ):
                    unchanged_count += 1
                    continue
                to_read.append(entry)

            loaded = parallel_read_utf8_files(to_read)
            upsert_rows: list[tuple[str, int, int, str, sqlite3.Binary]] = []
            for entry, raw in loaded:
                digest = sha256_bytes(raw)
                upsert_rows.append(
                    (entry.rel_posix, entry.mtime_ns, entry.size, digest, sqlite3.Binary(raw))
                )

            stale_keys = [k for k in existing if k not in live_keys]
            if upsert_rows or stale_keys:
                with conn:
                    if stale_keys:
                        conn.executemany(
                            "DELETE FROM snapshots WHERE path = ?",
                            [(k,) for k in stale_keys],
                        )
                    if upsert_rows:
                        conn.executemany(
                            "INSERT OR REPLACE INTO snapshots(path, mtime_ns, size, sha256, content) "
                            "VALUES (?, ?, ?, ?, ?)",
                            upsert_rows,
                        )

            return unchanged_count + len(upsert_rows)
        finally:
            conn.close()

    def revert_and_quarantine(self, file_path: Path | str) -> Path | None:
        """Save the rejected disk version to timestamped quarantine and atomically restore clean snapshot."""
        rel = self.relative_key(file_path)
        clean_text = self.get_snapshot(rel)
        if clean_text is None:
            return None

        target_path = self.root / rel
        if target_path.is_symlink():
            return None

        quarantine_path = self.quarantine_path_for(rel)

        rejected_bytes = b""
        if target_path.is_file():
            try:
                rejected_bytes = target_path.read_bytes()
            except OSError:
                rejected_bytes = b""

        _write_bytes_atomic(quarantine_path, rejected_bytes)
        _write_text_atomic(target_path, clean_text)
        return quarantine_path

    def accept_file(self, file_path: Path | str) -> Path:
        """Promote the current on-disk file content as the new clean snapshot and record diff hash."""
        rel = self.relative_key(file_path)
        target_path = self.root / rel
        if not target_path.is_file():
            raise FileNotFoundError(f"Cannot accept missing file: {target_path}")
        previous = self.get_snapshot(rel)
        current = _read_text_exact(target_path)
        if previous is not None and previous != current:
            self.record_accepted_diff(rel, previous, current)
        return self.update_snapshot(rel, content=current)

    def restore_from_quarantine_and_accept(
        self,
        file_path: Path | str,
        *,
        quarantine_path: Path | None = None,
    ) -> tuple[Path, bytes] | None:
        """Restore a quarantined edit atomically to disk, record exact diff hash, and update snapshot."""
        rel = self.relative_key(file_path)
        target_path = self.root / rel
        if target_path.is_symlink():
            return None

        qpath = quarantine_path or self.latest_quarantine_for(rel)
        previous = self.get_snapshot(rel)
        if qpath is not None and qpath.is_file():
            accepted_bytes = qpath.read_bytes()
            _write_bytes_atomic(target_path, accepted_bytes)
        elif target_path.is_file():
            accepted_bytes = target_path.read_bytes()
        else:
            return None

        accepted_text = accepted_bytes.decode("utf-8", errors="replace")
        if previous is not None and previous != accepted_text:
            self.record_accepted_diff(rel, previous, accepted_text)
        self.update_snapshot(rel, content=accepted_text)
        return (target_path, accepted_bytes)

    def _load_memory(self) -> list[dict[str, Any]]:
        if not self.memory_path.is_file():
            return []
        try:
            raw = json.loads(self.memory_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        entries = raw.get("accepted_diffs", []) if isinstance(raw, dict) else []
        return [e for e in entries if isinstance(e, dict)]

    def _save_memory(self, entries: list[dict[str, Any]]) -> None:
        trimmed = entries[-MEMORY_MAX_ENTRIES:]
        payload = json.dumps({"accepted_diffs": trimmed}, indent=2) + "\n"
        _write_text_atomic(self.memory_path, payload)

    def record_accepted_diff(self, file_path: Path | str, before_text: str, after_text: str) -> None:
        """Record an exact `(path, before_sha256, after_sha256)` pair in `.zerolemma/memory.json`."""
        rel = self.relative_key(file_path).as_posix()
        b_hash = sha256_text(before_text)
        a_hash = sha256_text(after_text)

        entries = self._load_memory()
        for existing in entries:
            if (
                existing.get("path") == rel
                and existing.get("before_sha256") == b_hash
                and existing.get("after_sha256") == a_hash
            ):
                return

        entries.append(
            {
                "path": rel,
                "before_sha256": b_hash,
                "after_sha256": a_hash,
                "accepted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
        self._save_memory(entries)

    def is_diff_accepted(self, file_path: Path | str, before_text: str, after_text: str) -> bool:
        """Return True only if this exact `(path, before_sha256, after_sha256)` was explicitly accepted."""
        try:
            rel = self.relative_key(file_path).as_posix()
        except ValueError:
            return False
        b_hash = sha256_text(before_text)
        a_hash = sha256_text(after_text)
        for entry in self._load_memory():
            if (
                entry.get("path") == rel
                and entry.get("before_sha256") == b_hash
                and entry.get("after_sha256") == a_hash
            ):
                return True
        return False

    def resolve_before_source(self, file_path: Path | str) -> tuple[str | None, str]:
        """Resolve baseline source from snapshot first, falling back to Git HEAD."""
        try:
            rel = self.relative_key(file_path)
        except ValueError:
            return (None, "none")

        snap_text = self.get_snapshot(rel)
        if snap_text is not None:
            return (snap_text, "snapshot")

        if is_git_repo(self.root):
            head_text = get_head_content(self.root, rel)
            if head_text is not None:
                return (head_text, "git:HEAD")

        return (None, "none")
