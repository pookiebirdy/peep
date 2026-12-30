# fast_fs.py — Python 3.11+, ZeroLemma Gate. Custom low-syscall os.scandir walker and parallel UTF-8 file reader.

from __future__ import annotations

import fnmatch
import os
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from zerolemma.config import Config, is_ignored_dir_name
from zerolemma.game_engines import (
    ROBLOX_IGNORED_DIRS,
    ROBLOX_XML_EXTENSIONS,
    ROBLOX_XML_MAX_BYTES,
    UNITY_IGNORED_DIRS,
    is_roblox_project_root,
    is_unity_project_root,
)
from zerolemma.language_catalog import AUTO_WATCH_EXTENSION_MAP, FILENAME_MAP
from zerolemma.languages import EXTENSION_MAP, available_languages

_AVAILABLE_NATIVE_SET: frozenset[str] = frozenset(available_languages())

# Unified O(1) lookup table built once at import time (zero Path() allocations in hot loop)
_FAST_EXT_MAP: dict[str, str] = dict(AUTO_WATCH_EXTENSION_MAP)
for _ext, _lang in EXTENSION_MAP.items():
    if _lang in _AVAILABLE_NATIVE_SET:
        _FAST_EXT_MAP[_ext] = _lang


@dataclass(frozen=True, slots=True)
class FastFileEntry:
    """Zero-extra-syscall file entry populated directly from OS scandir / WIN32_FIND_DATAW."""

    abs_path: str
    rel_posix: str
    language: str
    mtime_ns: int
    size: int


def _compile_ignore_patterns(patterns: Sequence[str]) -> tuple[tuple[str, str | None, str | None], ...]:
    """Pre-normalize ignore globs into fast prefix/tail/glob tuples (zero Path objects per file)."""
    compiled: list[tuple[str, str | None, str | None]] = []
    for raw in patterns:
        norm = raw.replace("\\", "/").lstrip("./")
        prefix: str | None = norm[:-3].rstrip("/") if norm.endswith("/**") else None
        tail: str | None = norm[3:] if norm.startswith("**/") else None
        compiled.append((norm, prefix, tail))
    return tuple(compiled)


def _fast_is_ignored(
    rel_posix: str,
    name: str,
    compiled: tuple[tuple[str, str | None, str | None], ...],
) -> bool:
    for norm, prefix, tail in compiled:
        if prefix is not None:
            if rel_posix == prefix or rel_posix.startswith(prefix + "/"):
                return True
        if tail is not None:
            if fnmatch.fnmatch(rel_posix, tail) or fnmatch.fnmatch(name, tail):
                return True
        if fnmatch.fnmatch(rel_posix, norm):
            return True
    return False


def _detect_lang_fast(filename: str) -> str | None:
    low = filename.lower()
    by_name = FILENAME_MAP.get(low)
    if by_name is not None:
        return by_name
    dot = low.rfind(".")
    if dot <= 0:
        return None
    return _FAST_EXT_MAP.get(low[dot:])


def fast_has_git_marker(root: Path) -> bool:
    """Check in <0.1ms whether `root` or any ancestor has a `.git` folder/file without spawning git.exe."""
    cur = str(root.resolve())
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            return True
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def fast_walk_source_files(
    root: Path,
    config: Config,
    *,
    max_files: int = 0,
) -> list[FastFileEntry]:
    """Walk `root` via native os.scandir() (WIN32_FIND_DATAW on Windows) with zero extra stat/resolve syscalls."""
    root_path = root.resolve()
    root_str = str(root_path)
    compiled_ignore = _compile_ignore_patterns(config.ignore)
    max_bytes = config.max_file_size_bytes
    extra_ignored_dirs: set[str] = set()
    if is_unity_project_root(root_path):
        extra_ignored_dirs.update(UNITY_IGNORED_DIRS)
    if is_roblox_project_root(root_path):
        extra_ignored_dirs.update(ROBLOX_IGNORED_DIRS)

    results: list[FastFileEntry] = []
    stack: list[tuple[str, str]] = [(root_str, "")]

    while stack:
        abs_dir, rel_prefix = stack.pop()
        try:
            with os.scandir(abs_dir) as it:
                entries = list(it)
        except OSError:
            continue

        # Single-pass virtualenv detection: if `pyvenv.cfg` sits in this folder, skip the entire subtree!
        if rel_prefix and any(e.name.lower() == "pyvenv.cfg" for e in entries):
            continue

        subdirs: list[tuple[str, str]] = []
        for entry in entries:
            name = entry.name
            try:
                if entry.is_symlink():
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue

            rel_posix = f"{rel_prefix}/{name}" if rel_prefix else name

            if is_dir:
                if is_ignored_dir_name(name) or (extra_ignored_dirs and name.lower() in extra_ignored_dirs):
                    continue
                if compiled_ignore and _fast_is_ignored(rel_posix, name, compiled_ignore):
                    continue
                subdirs.append((entry.path, rel_posix))
                continue

            lang = _detect_lang_fast(name)
            if lang is None:
                continue
            if compiled_ignore and _fast_is_ignored(rel_posix, name, compiled_ignore):
                continue

            try:
                # On Windows, DirEntry.stat(follow_symlinks=False) reads cached WIN32_FIND_DATAW (0 syscalls!)
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue

            dot = name.rfind(".")
            ext_low = name[dot:].lower() if dot > 0 else ""
            size_limit = ROBLOX_XML_MAX_BYTES if ext_low in ROBLOX_XML_EXTENSIONS else max_bytes
            if size_limit > 0 and st.st_size > size_limit:
                continue

            results.append(
                FastFileEntry(
                    abs_path=entry.path,
                    rel_posix=rel_posix,
                    language=lang,
                    mtime_ns=st.st_mtime_ns,
                    size=st.st_size,
                )
            )
            if max_files > 0 and len(results) >= max_files:
                return results

        # Push subdirs in reverse so traversal order stays deterministic
        for sub in reversed(subdirs):
            stack.append(sub)

    return results


def _read_single_utf8(entry: FastFileEntry) -> tuple[FastFileEntry, bytes] | None:
    try:
        with open(entry.abs_path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    if b"\x00" in raw:
        return None
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return (entry, raw)


def parallel_read_utf8_files(
    entries: Sequence[FastFileEntry],
    *,
    max_workers: int = 8,
) -> list[tuple[FastFileEntry, bytes]]:
    """Read and validate UTF-8 source files in parallel across a bounded worker pool."""
    if not entries:
        return []
    if len(entries) <= 8:
        out: list[tuple[FastFileEntry, bytes]] = []
        for entry in entries:
            item = _read_single_utf8(entry)
            if item is not None:
                out.append(item)
        return out

    workers = min(max_workers, len(entries))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [item for item in pool.map(_read_single_utf8, entries) if item is not None]
