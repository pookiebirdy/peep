# git_utils.py — Python 3.11+, ZeroLemma Gate. Git subprocess helpers, ignore resolution, and pre-commit hook installer.

from __future__ import annotations

import fnmatch
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

GIT_TIMEOUT_SECONDS = 15
GIT_CHECK_IGNORE_BATCH_SIZE = 2000
PRE_COMMIT_MARKER = "# ZeroLemma Gate pre-commit hook"

_PRE_COMMIT_SCRIPT = """#!/usr/bin/env sh
# ZeroLemma Gate pre-commit hook

if command -v zl >/dev/null 2>&1; then
  zl check --staged
  rc=$?
elif command -v python3 >/dev/null 2>&1; then
  python3 -m zerolemma.cli check --staged
  rc=$?
elif command -v python >/dev/null 2>&1; then
  python -m zerolemma.cli check --staged
  rc=$?
else
  echo "ZeroLemma Gate: 'zl' executable not found on PATH." >&2
  exit 1
fi

if [ "$rc" -ne 0 ]; then
  echo "" >&2
  echo "Commit BLOCKED by ZeroLemma Gate. Fix the violations above and re-stage." >&2
  echo "Human override (if intentional): allow symbols in zerolemma.toml or run 'git commit --no-verify'." >&2
fi
exit "$rc"
"""


class GitError(RuntimeError):
    """Raised when a required git invocation fails or git is unavailable."""


def _run_git(
    root: Path,
    args: Sequence[str],
    *,
    check: bool = False,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run a git command in `root` with captured output and bounded timeout."""
    cmd = ["git", *args]
    extra_kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        extra_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if input_bytes is None:
        extra_kwargs["stdin"] = subprocess.DEVNULL
    else:
        extra_kwargs["input"] = input_bytes
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
            **extra_kwargs,  # type: ignore[arg-type]
        )
    except FileNotFoundError as exc:
        raise GitError("git executable not found on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git command timed out after {GIT_TIMEOUT_SECONDS}s: {' '.join(cmd)}") from exc
    except OSError as exc:
        raise GitError(f"Failed to execute git in {root}: {exc}") from exc

    if check and proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        stdout = proc.stdout.decode("utf-8", errors="replace").strip()
        detail = stderr or stdout or f"exit status {proc.returncode}"
        raise GitError(f"{' '.join(cmd)} failed: {detail}")

    return proc


def is_git_repo(root: Path) -> bool:
    """Return True if `root` is inside a Git working tree (fast `.git` check avoids spawning git.exe)."""
    from zerolemma.fast_fs import fast_has_git_marker

    target = Path(root)
    if not target.exists():
        return False
    if not fast_has_git_marker(target):
        return False
    try:
        proc = _run_git(target, ["rev-parse", "--is-inside-work-tree"])
    except GitError:
        return False
    return proc.returncode == 0 and proc.stdout.decode("utf-8", errors="replace").strip().lower() == "true"


def get_git_root(start: Path) -> Path | None:
    """Resolve the top-level Git repository directory containing `start`, or None."""
    target = Path(start).resolve()
    if target.is_file():
        target = target.parent
    if not target.exists():
        return None
    try:
        proc = _run_git(target, ["rev-parse", "--show-toplevel"])
    except GitError:
        return None
    if proc.returncode != 0:
        return None
    raw = proc.stdout.decode("utf-8", errors="replace").strip()
    return Path(raw).resolve() if raw else None


def _to_git_rel_posix(root: Path, rel_path: Path | str) -> str:
    """Resolve a path relative to the Git repository root as POSIX slashes."""
    root_resolved = Path(root).resolve()
    candidate = Path(rel_path)
    if not (root_resolved / ".git").exists():
        git_root = get_git_root(root_resolved)
        if git_root is not None and git_root != root_resolved:
            abs_path = candidate.resolve() if candidate.is_absolute() else (root_resolved / candidate).resolve()
            try:
                return abs_path.relative_to(git_root).as_posix()
            except ValueError:
                pass
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(root_resolved).as_posix()
        except ValueError:
            return candidate.as_posix()
    return candidate.as_posix().lstrip("./")


def _parse_gitignore_rules(gitignore_path: Path) -> list[tuple[bool, str, bool, bool]]:
    """Parse `.gitignore` into `(negated, pattern, dir_only, anchored)` tuples."""
    if not gitignore_path.is_file():
        return []
    try:
        raw_lines = gitignore_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    rules: list[tuple[bool, str, bool, bool]] = []
    for raw_line in raw_lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:]
        if not line:
            continue
        dir_only = line.endswith("/")
        if dir_only:
            line = line.rstrip("/")
        anchored = line.startswith("/")
        if anchored:
            line = line.lstrip("/")
        if not line:
            continue
        rules.append((negated, line, dir_only, anchored))
    return rules


def _match_gitignore_glob(path_text: str, pattern: str) -> bool:
    if fnmatch.fnmatchcase(path_text, pattern):
        return True
    if pattern.startswith("**/"):
        tail = pattern[3:]
        if fnmatch.fnmatchcase(path_text, tail) or fnmatch.fnmatchcase(path_text.rsplit("/", 1)[-1], tail):
            return True
    if pattern.endswith("/**"):
        prefix = pattern[:-3].rstrip("/")
        if path_text == prefix or path_text.startswith(prefix + "/"):
            return True
    return False


def _match_gitignore_rule(posix_path: str, pattern: str, dir_only: bool, anchored: bool) -> bool:
    parts = posix_path.split("/")
    has_slash = "/" in pattern

    if dir_only:
        if len(parts) < 2:
            return False
        if anchored or has_slash:
            for idx in range(1, len(parts)):
                if _match_gitignore_glob("/".join(parts[:idx]), pattern):
                    return True
            return False
        return any(fnmatch.fnmatchcase(seg, pattern) for seg in parts[:-1])

    if anchored or has_slash:
        if _match_gitignore_glob(posix_path, pattern):
            return True
        for idx in range(1, len(parts)):
            if _match_gitignore_glob("/".join(parts[:idx]), pattern):
                return True
        return False

    return any(fnmatch.fnmatchcase(seg, pattern) for seg in parts)


def _fallback_gitignore_match(root: Path, posix_paths: Sequence[str]) -> set[str]:
    rules = _parse_gitignore_rules(root / ".gitignore")
    if not rules:
        return set()

    ignored: set[str] = set()
    for posix_path in posix_paths:
        is_ignored = False
        for negated, pattern, dir_only, anchored in rules:
            if _match_gitignore_rule(posix_path, pattern, dir_only, anchored):
                is_ignored = not negated
        if is_ignored:
            ignored.add(posix_path)
    return ignored


def is_git_ignored(root: Path, rel_paths: Sequence[Path]) -> set[str]:
    """Return the subset of `rel_paths` (as POSIX strings) ignored by `.gitignore`."""
    if not rel_paths:
        return set()

    root_resolved = Path(root).resolve()
    posix_paths = [Path(p).as_posix().lstrip("./") for p in rel_paths]
    posix_paths = [p for p in posix_paths if p]
    if not posix_paths:
        return set()

    if not is_git_repo(root_resolved):
        return _fallback_gitignore_match(root_resolved, posix_paths)

    ignored: set[str] = set()
    for start in range(0, len(posix_paths), GIT_CHECK_IGNORE_BATCH_SIZE):
        batch = posix_paths[start : start + GIT_CHECK_IGNORE_BATCH_SIZE]
        payload = ("\0".join(batch) + "\0").encode("utf-8")
        try:
            proc = _run_git(
                root_resolved,
                ["check-ignore", "--stdin", "-z"],
                input_bytes=payload,
            )
        except GitError:
            return _fallback_gitignore_match(root_resolved, posix_paths)

        if proc.returncode not in (0, 1):
            return _fallback_gitignore_match(root_resolved, posix_paths)

        if proc.returncode == 0 and proc.stdout:
            for raw_item in proc.stdout.split(b"\0"):
                if raw_item:
                    ignored.add(raw_item.decode("utf-8", errors="replace").lstrip("./"))

    return ignored


def get_modified_files(root: Path, staged: bool = False) -> list[Path]:
    """Return relative Paths of modified files (staged index or working tree vs HEAD)."""
    root_resolved = Path(root).resolve()
    if not is_git_repo(root_resolved):
        raise GitError(f"Not a git repository: {root_resolved}")

    if staged:
        args = ["-c", "core.quotepath=false", "diff", "--relative", "--cached", "--name-only", "--diff-filter=AM"]
        proc = _run_git(root_resolved, args, check=True)
    else:
        head_check = _run_git(root_resolved, ["rev-parse", "--verify", "--quiet", "HEAD"])
        if head_check.returncode != 0:
            raise GitError(
                "Git repository has no commits yet (HEAD does not exist). "
                "Create an initial commit or check staged files with --staged."
            )
        args = ["-c", "core.quotepath=false", "diff", "--relative", "--name-only", "--diff-filter=AM", "HEAD"]
        proc = _run_git(root_resolved, args, check=True)

    output = proc.stdout.decode("utf-8", errors="replace")
    return [Path(line.strip()) for line in output.splitlines() if line.strip()]


def get_head_content(root: Path, rel_path: Path | str) -> str | None:
    """Return the UTF-8 content of `rel_path` at HEAD, or None if absent/untracked."""
    root_resolved = Path(root).resolve()
    posix_rel = _to_git_rel_posix(root_resolved, rel_path)
    try:
        proc = _run_git(root_resolved, ["show", f"HEAD:{posix_rel}"])
    except GitError:
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def get_staged_content(root: Path, rel_path: Path | str) -> str | None:
    """Return the UTF-8 content of `rel_path` in the Git index, or None if absent."""
    root_resolved = Path(root).resolve()
    posix_rel = _to_git_rel_posix(root_resolved, rel_path)
    try:
        proc = _run_git(root_resolved, ["show", f":{posix_rel}"])
    except GitError:
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def install_pre_commit_hook(root: Path, force: bool = False) -> Path:
    """Install a POSIX pre-commit hook running `zl check --staged` inside the repo's hooks dir."""
    root_resolved = Path(root).resolve()
    if not is_git_repo(root_resolved):
        raise GitError(f"Not a git repository: {root_resolved}")

    proc = _run_git(root_resolved, ["rev-parse", "--git-path", "hooks"], check=True)
    raw_hooks = proc.stdout.decode("utf-8", errors="replace").strip()
    hooks_dir = Path(raw_hooks)
    if not hooks_dir.is_absolute():
        hooks_dir = (root_resolved / hooks_dir).resolve()

    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"

    if hook_path.exists():
        existing = hook_path.read_text(encoding="utf-8", errors="replace")
        if PRE_COMMIT_MARKER not in existing and not force:
            raise FileExistsError(
                f"Existing pre-commit hook at {hook_path} is not managed by ZeroLemma Gate. "
                "Re-run with force=True to overwrite."
            )

    with hook_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(_PRE_COMMIT_SCRIPT)

    try:
        mode = hook_path.stat().st_mode
        hook_path.chmod(mode | 0o755)
    except OSError:
        pass

    return hook_path
