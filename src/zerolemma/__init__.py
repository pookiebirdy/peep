# __init__.py — Python 3.11+, ZeroLemma Gate. Package version and shared foundation exports.

from __future__ import annotations

from zerolemma.config import Config, ConfigError, load_config
from zerolemma.rules.base import CheckResult, Rule, Severity, Violation

__version__ = "0.3.1"

__all__ = [
    "__version__",
    "CheckResult",
    "Config",
    "ConfigError",
    "Rule",
    "Severity",
    "Violation",
    "load_config",
]
