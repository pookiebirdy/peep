# watcher.py — Python 3.11+, ZeroLemma Gate. Loop-safe debounced batch watcher with SHA-256 breaker and write stability.

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from zerolemma.ai_feedback import clear_blocked_notice, write_blocked_notice
from zerolemma.config import Config
from zerolemma.engine import check_batch
from zerolemma.git_utils import is_git_ignored
from zerolemma.graph import RepoGraphIndex
from zerolemma.parser import detect_language
from zerolemma.rules.base import CheckResult, FileChange
from zerolemma.snapshots import SnapshotManager, sha256_bytes

OWN_WRITE_TTL_S = 3.0
DEFAULT_WRITE_STABILITY_MS = 50
_STABILITY_MAX_CHECKS = 4
_POLL_SLEEP_S = 0.2


def _read_disk_bytes_safe(path: Path) -> bytes | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return raw


def _wait_for_stable_bytes(path: Path, stability_ms: int) -> bytes | None:
    """Confirm file size and mtime settle across `stability_ms` before reading."""
    if stability_ms <= 0:
        return _read_disk_bytes_safe(path)

    delay_s = stability_ms / 1000.0
    prev_sig: tuple[int, int] | None = None
    for _ in range(_STABILITY_MAX_CHECKS):
        try:
            st = path.stat()
        except OSError:
            return None
        sig = (st.st_size, st.st_mtime_ns)
        if prev_sig is not None and sig == prev_sig:
            return _read_disk_bytes_safe(path)
        prev_sig = sig
        time.sleep(delay_s)

    return _read_disk_bytes_safe(path)


class _BatchedEventHandler(FileSystemEventHandler):
    """Forwards supported file creation, modification, and move events to the batch watcher."""

    def __init__(self, watcher: SabotageWatcher) -> None:
        super().__init__()
        self._watcher = watcher

    def _enqueue(self, raw_path: str | bytes) -> None:
        path = Path(os.fsdecode(raw_path))
        if detect_language(path) is None:
            return
        if self._watcher.config.is_ignored(path, self._watcher.root):
            return
        self._watcher._enqueue_path(path)

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._enqueue(event.src_path)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._enqueue(event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._enqueue(event.dest_path)


class SabotageWatcher:
    """Batched, SHA-256 loop-safe watchdog monitor with cross-file move resolution and auto-revert."""

    def __init__(
        self,
        root: Path,
        config: Config,
        *,
        auto_revert: bool | None = None,
        debounce_ms: int | None = None,
        stability_ms: int = DEFAULT_WRITE_STABILITY_MS,
        on_result: Callable[[CheckResult, Path | None], None] | None = None,
        on_ready: Callable[[int], None] | None = None,
        on_scan_start: Callable[[Path], None] | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.config = config
        self.auto_revert = config.auto_revert if auto_revert is None else auto_revert
        self.debounce_ms = config.debounce_ms if debounce_ms is None else debounce_ms
        self.stability_ms = max(0, stability_ms)
        self.on_result = on_result
        self.on_ready = on_ready
        self.on_scan_start = on_scan_start
        self.snapshots = SnapshotManager(self.root, self.config)
        self.graph = RepoGraphIndex(self.root, self.config)
        self.snapshot_count: int = 0

        self._lock = threading.Lock()
        self._process_lock = threading.Lock()
        self._pending_paths: set[Path] = set()
        self._batch_timer: threading.Timer | None = None
        self._own_writes: dict[tuple[Path, str], float] = {}
        self._active_blocked: dict[str, tuple[CheckResult, Path | None]] = {}
        self._observer: Any = None
        self._stopped = threading.Event()
        self._paused = threading.Event()

    @property
    def paused(self) -> bool:
        """Return True while the watcher is paused and ignoring edits."""
        return self._paused.is_set()

    def pause(self) -> None:
        """Pause file monitoring and cancel any pending debounce batch."""
        self._paused.set()
        with self._lock:
            timer = self._batch_timer
            self._batch_timer = None
            self._pending_paths.clear()
        if timer is not None:
            timer.cancel()

    def resume(self, *, resync: bool = True) -> int:
        """Resume watching, optionally re-baselining edits made while paused."""
        with self._process_lock:
            if resync:
                try:
                    self.snapshot_count = self.snapshots.snapshot_workspace()
                except OSError:
                    pass
                try:
                    self.graph.index_workspace()
                except Exception:
                    pass
            self._active_blocked.clear()
            clear_blocked_notice(self.root)
            self._paused.clear()
            return self.snapshot_count

    def _prune_own_writes_locked(self, now: float) -> None:
        expired = [key for key, deadline in self._own_writes.items() if now > deadline]
        for key in expired:
            del self._own_writes[key]

    def register_own_write(self, file_path: Path, content_bytes: bytes) -> None:
        """Register `(path, sha256)` written by ZeroLemma so watchdog ignores self-triggered events."""
        resolved = Path(file_path).resolve()
        digest = sha256_bytes(content_bytes)
        deadline = time.monotonic() + OWN_WRITE_TTL_S
        with self._lock:
            self._prune_own_writes_locked(time.monotonic())
            self._own_writes[(resolved, digest)] = deadline

    def _is_own_write(self, resolved: Path, raw_bytes: bytes) -> bool:
        digest = sha256_bytes(raw_bytes)
        now = time.monotonic()
        with self._lock:
            self._prune_own_writes_locked(now)
            deadline = self._own_writes.get((resolved, digest))
            return deadline is not None and now <= deadline

    def _enqueue_path(self, file_path: Path) -> None:
        resolved = file_path.resolve()
        delay_s = max(0.0, self.debounce_ms / 1000.0)
        with self._lock:
            if self._stopped.is_set() or self._paused.is_set():
                return
            self._pending_paths.add(resolved)
            if self._batch_timer is not None:
                self._batch_timer.cancel()
            timer = threading.Timer(delay_s, self._flush_batch)
            timer.daemon = True
            self._batch_timer = timer
            timer.start()

    def _flush_batch(self) -> None:
        with self._lock:
            self._batch_timer = None
            if self._stopped.is_set() or self._paused.is_set():
                self._pending_paths.clear()
                return
            batch = sorted(self._pending_paths)
            self._pending_paths.clear()
        if batch:
            self.process_batch(batch, check_stability=True)

    def process_batch(
        self,
        file_paths: Sequence[Path],
        *,
        check_stability: bool = False,
    ) -> list[tuple[CheckResult, Path | None]]:
        """Evaluate a batch of changed files together via `check_batch` for cross-file move detection."""
        if self._paused.is_set():
            return []
        with self._process_lock:
            if self._paused.is_set():
                return []
            prepared: list[tuple[Path, Path, str, str, bytes]] = []
            seen: set[Path] = set()

            for raw_item in file_paths:
                raw_path = Path(raw_item)
                if raw_path.is_symlink():
                    continue
                resolved = raw_path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)

                try:
                    rel = self.snapshots.relative_key(resolved)
                except ValueError:
                    continue

                if resolved.is_symlink() or not resolved.is_file():
                    continue
                if self.config.is_ignored(rel, self.root):
                    continue
                lang = detect_language(resolved)
                if lang is None:
                    continue

                raw_bytes = (
                    _wait_for_stable_bytes(resolved, self.stability_ms)
                    if check_stability
                    else _read_disk_bytes_safe(resolved)
                )
                if raw_bytes is None:
                    continue

                # SHA-256 loop breaker: skip files written by ZeroLemma itself.
                if self._is_own_write(resolved, raw_bytes):
                    continue

                current = raw_bytes.decode("utf-8")
                before = self.snapshots.get_snapshot(resolved)

                if before is None:
                    if rel.as_posix() in is_git_ignored(self.root, [rel]):
                        continue
                    self.snapshots.update_snapshot(resolved, content=current, record_journal=False)
                    continue

                if current == before:
                    continue

                if self.snapshots.is_diff_accepted(rel, before, current):
                    self.snapshots.update_snapshot(resolved, content=current)
                    continue

                if self.on_scan_start is not None:
                    self.on_scan_start(rel)

                prepared.append((resolved, rel, before, current, raw_bytes))

            if not prepared:
                return []

            changes = [
                FileChange(
                    file_path=rel.as_posix(),
                    before_source=before,
                    after_source=current,
                    language=detect_language(resolved),
                )
                for resolved, rel, before, current, _raw in prepared
            ]
            results = check_batch(changes, config=self.config, graph=self.graph)

            outcomes: list[tuple[CheckResult, Path | None]] = []
            blocked_dirty = False
            for (resolved, rel, before, current, _raw), result in zip(prepared, results):
                if result.skipped:
                    continue

                rel_key = rel.as_posix()
                quarantine_path: Path | None = None
                if result.status == "CLEAN":
                    self.snapshots.update_snapshot(resolved, content=current)
                    self.graph.update_file(resolved, content=current)
                    if rel_key in self._active_blocked:
                        del self._active_blocked[rel_key]
                        blocked_dirty = True
                else:
                    if self.auto_revert:
                        self.register_own_write(resolved, before.encode("utf-8"))
                        quarantine_path = self.snapshots.revert_and_quarantine(resolved)
                        self.register_own_write(resolved, before.encode("utf-8"))
                    self._active_blocked[rel_key] = (result, quarantine_path)
                    blocked_dirty = True

                outcomes.append((result, quarantine_path))

            if blocked_dirty:
                write_blocked_notice(
                    self.root,
                    self._active_blocked,
                    auto_reverted=self.auto_revert,
                )

        if self.on_result is not None:
            for result, quarantine_path in outcomes:
                self.on_result(result, quarantine_path)

        return outcomes

    def process_file_change(self, file_path: Path) -> tuple[CheckResult, Path | None] | None:
        """Evaluate a single changed file immediately (delegating through the batch pipeline)."""
        outcomes = self.process_batch([Path(file_path)], check_stability=False)
        return outcomes[0] if outcomes else None

    def accept_blocked_file(
        self,
        file_path: Path | str,
        *,
        quarantine_path: Path | None = None,
    ) -> Path | None:
        """Atomically restore a quarantined edit (if any), register own write, and accept baseline."""
        with self._process_lock:
            restored = self.snapshots.restore_from_quarantine_and_accept(
                file_path,
                quarantine_path=quarantine_path,
            )
            if restored is None:
                return None
            target_path, accepted_bytes = restored
            self.register_own_write(target_path, accepted_bytes)
            self.graph.update_file(target_path, content=accepted_bytes.decode("utf-8", errors="replace"))
            try:
                rel_key = self.snapshots.relative_key(target_path).as_posix()
            except ValueError:
                rel_key = str(file_path)
            if rel_key in self._active_blocked:
                del self._active_blocked[rel_key]
                write_blocked_notice(
                    self.root,
                    self._active_blocked,
                    auto_reverted=self.auto_revert,
                )
            return target_path

    def start(self, *, background_index: bool = False) -> None:
        """Snapshot the workspace, start the background observer, and index the repo call graph."""
        self._stopped.clear()
        self._paused.clear()
        self._active_blocked.clear()
        clear_blocked_notice(self.root)
        self.snapshot_count = self.snapshots.snapshot_workspace()

        def _do_index() -> None:
            try:
                self.graph.index_workspace()
            except Exception:
                pass

        if background_index:
            threading.Thread(target=_do_index, daemon=True).start()
        else:
            _do_index()

        if self.on_ready is not None:
            self.on_ready(self.snapshot_count)

        handler = _BatchedEventHandler(self)
        observer = Observer()
        observer.daemon = True
        observer.schedule(handler, str(self.root), recursive=True)
        observer.start()
        self._observer = observer

    def stop(self, *, timeout: float = 0.6) -> None:
        """Cancel pending batch timer and cleanly shut down the observer without long stalls."""
        self._stopped.set()
        with self._lock:
            timer = self._batch_timer
            self._batch_timer = None
            self._pending_paths.clear()
        if timer is not None:
            timer.cancel()

        observer = self._observer
        self._observer = None
        if observer is not None:
            try:
                observer.stop()
                observer.join(timeout=timeout)
            except Exception:
                pass

    def run_forever(self) -> None:
        """Start watching and block until KeyboardInterrupt, always cleaning up."""
        self.start()
        try:
            while not self._stopped.is_set():
                time.sleep(_POLL_SLEEP_S)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
