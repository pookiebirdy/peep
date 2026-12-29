# config.py — Python 3.11+, ZeroLemma Gate. TOML config loader, defaults, and ignore path matching.

from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from zerolemma.rules.base import Severity

CONFIG_FILENAME = "zerolemma.toml"
DEFAULT_MAX_LINE_DROP_PERCENT = 30
DEFAULT_MIN_LINES_FOR_MASS_DELETION = 25
DEFAULT_DEBOUNCE_MS = 300
DEFAULT_MAX_FILE_SIZE_BYTES = 512 * 1024  # 512 KB cap avoids generated/minified multi-MB dumps
VALID_SEVERITIES: frozenset[str] = frozenset({"error", "warn", "off"})

ALWAYS_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".zerolemma",
        "node_modules",
        "venv",
        ".venv",
        "env",
        ".env",
        "site-packages",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".next",
        ".nuxt",
        ".gradle",
        ".idea",
        ".vs",
        ".eggs",
        "build",
        "dist",
        "target",
        "vendor",
        "third_party",
        "coverage",
    }
)


def is_ignored_dir_name(name: str) -> bool:
    """Return True if a directory name is an ignored build, cache, vendor, or virtualenv folder."""
    low = name.lower()
    if low in ALWAYS_IGNORED_DIRS:
        return True
    if low.startswith(".venv") or low.startswith("venv_") or low.startswith("venv-"):
        return True
    if low.endswith(".egg-info"):
        return True
    return False

DEFAULT_IGNORE_PATTERNS: tuple[str, ...] = (
    "dist/**",
    "build/**",
    "node_modules/**",
)

DEFAULT_RULE_SEVERITIES: dict[str, Severity] = {
    "ZL000": "error",
    "ZL001": "error",
    "ZL002": "error",
    "ZL003": "error",
    "ZL004": "warn",
    "ZL005": "error",
    "ZL006": "error",
    "ZL007": "error",
    "ZL008": "warn",
    "ZL009": "error",
    "ZL010": "warn",
}

DEFAULT_CONFIG_TOML = """\
[zerolemma]
max_line_drop_percent = 30
auto_revert = false
ignore = ["dist/**", "build/**", "node_modules/**"]
allow_deleted_symbols = []

[rules]
ZL000 = "error"   # Syntax broken
ZL001 = "error"   # Lazy truncation
ZL002 = "error"   # Stealth symbol deletion
ZL003 = "error"   # Error swallowing
ZL004 = "warn"    # Safety/guard stripping
ZL005 = "error"   # Mass deletion
ZL006 = "error"   # Logic collapse / stubbing
ZL007 = "error"   # Test sabotage
ZL008 = "warn"    # Decorator / attribute stripped
ZL009 = "error"   # Broken call graph (live callers broken)
ZL010 = "warn"    # Collateral logical block deleted
"""


class ConfigError(RuntimeError):
    """Raised when zerolemma.toml cannot be parsed or contains invalid values."""


@dataclass(slots=True)
class Config:
    """Resolved ZeroLemma Gate runtime configuration."""

    root: Path = field(default_factory=Path.cwd)
    max_line_drop_percent: int = DEFAULT_MAX_LINE_DROP_PERCENT
    min_lines_for_mass_deletion: int = DEFAULT_MIN_LINES_FOR_MASS_DELETION
    auto_revert: bool = False
    debounce_ms: int = DEFAULT_DEBOUNCE_MS
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES
    ignore: list[str] = field(default_factory=lambda: list(DEFAULT_IGNORE_PATTERNS))
    allow_deleted_symbols: list[str] = field(default_factory=list)
    rules: dict[str, Severity] = field(default_factory=lambda: dict(DEFAULT_RULE_SEVERITIES))

    def rule_severity(self, rule_id: str) -> Severity:
        return self.rules.get(rule_id.upper(), DEFAULT_RULE_SEVERITIES.get(rule_id.upper(), "error"))

    def is_rule_enabled(self, rule_id: str) -> bool:
        return self.rule_severity(rule_id) != "off"

    def is_symbol_allowed_deleted(self, symbol: str) -> bool:
        if not self.allow_deleted_symbols:
            return False
        leaf = symbol.split(".")[-1].split("::")[-1]
        for pattern in self.allow_deleted_symbols:
            if fnmatch.fnmatch(symbol, pattern) or fnmatch.fnmatch(leaf, pattern):
                return True
        return False

    def is_ignored(self, path: Path | str, root: Path | None = None) -> bool:
        base = (root or self.root).resolve()
        candidate = Path(path)
        if candidate.is_absolute():
            try:
                rel = candidate.resolve().relative_to(base)
            except ValueError:
                rel = candidate
        else:
            rel = candidate

        posix_rel = rel.as_posix().replace("\\", "/")
        while posix_rel.startswith("./"):
            posix_rel = posix_rel[2:]
        parts = [part for part in posix_rel.split("/") if part]
        if any(is_ignored_dir_name(part) for part in parts):
            return True
        for pattern in self.ignore:
            norm = pattern.replace("\\", "/")
            while norm.startswith("./"):
                norm = norm[2:]
            if _match_glob(posix_rel, norm):
                return True
        return False


def _match_glob(posix_path: str, pattern: str) -> bool:
    if fnmatch.fnmatch(posix_path, pattern):
        return True
    if pattern.endswith("/**"):
        prefix = pattern[:-3].rstrip("/")
        if posix_path == prefix or posix_path.startswith(prefix + "/"):
            return True
    if pattern.startswith("**/"):
        tail = pattern[3:]
        if fnmatch.fnmatch(posix_path, tail) or fnmatch.fnmatch(Path(posix_path).name, tail):
            return True
    return False


def find_project_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    if current.is_file():
        current = current.parent
    for directory in (current, *current.parents):
        if (directory / CONFIG_FILENAME).is_file() or (directory / ".git").exists():
            return directory
    return current


def load_config(root: Path | None = None, config_path: Path | None = None) -> Config:
    project_root = (root.resolve() if root is not None else find_project_root())
    toml_path = config_path.resolve() if config_path is not None else (project_root / CONFIG_FILENAME)

    cfg = Config(root=project_root)
    if not toml_path.is_file():
        if config_path is not None:
            raise ConfigError(f"Config file not found: {toml_path}")
        return cfg

    try:
        raw = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Failed to parse {toml_path}: {exc}") from exc

    zl_section = raw.get("zerolemma", {})
    if not isinstance(zl_section, dict):
        raise ConfigError("[zerolemma] section must be a TOML table.")

    if "max_line_drop_percent" in zl_section:
        val = zl_section["max_line_drop_percent"]
        if not isinstance(val, int) or isinstance(val, bool) or not (1 <= val <= 100):
            raise ConfigError("max_line_drop_percent must be an integer between 1 and 100.")
        cfg.max_line_drop_percent = val

    if "min_lines_for_mass_deletion" in zl_section:
        val = zl_section["min_lines_for_mass_deletion"]
        if not isinstance(val, int) or isinstance(val, bool) or val < 1:
            raise ConfigError("min_lines_for_mass_deletion must be an integer >= 1.")
        cfg.min_lines_for_mass_deletion = val

    if "auto_revert" in zl_section:
        val = zl_section["auto_revert"]
        if not isinstance(val, bool):
            raise ConfigError("auto_revert must be a boolean.")
        cfg.auto_revert = val

    if "debounce_ms" in zl_section:
        val = zl_section["debounce_ms"]
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            raise ConfigError("debounce_ms must be a non-negative integer.")
        cfg.debounce_ms = val

    if "ignore" in zl_section:
        val = zl_section["ignore"]
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise ConfigError("ignore must be a list of glob strings.")
        cfg.ignore = list(val)

    if "allow_deleted_symbols" in zl_section:
        val = zl_section["allow_deleted_symbols"]
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise ConfigError("allow_deleted_symbols must be a list of symbol strings.")
        cfg.allow_deleted_symbols = list(val)

    rules_section = raw.get("rules", {})
    if not isinstance(rules_section, dict):
        raise ConfigError("[rules] section must be a TOML table.")

    for key, sev in rules_section.items():
        norm_key = str(key).upper()
        if not isinstance(sev, str) or sev.lower() not in VALID_SEVERITIES:
            raise ConfigError(f"Invalid severity for rule {norm_key}: {sev!r} (expected error|warn|off).")
        cfg.rules[norm_key] = sev.lower()  # type: ignore[assignment]

    return cfg


def write_default_config(target_dir: Path, force: bool = False) -> Path:
    dest = target_dir.resolve() / CONFIG_FILENAME
    if dest.exists() and not force:
        raise FileExistsError(f"{dest} already exists.")
    dest.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    return dest
