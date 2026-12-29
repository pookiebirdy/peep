# test_rules.py — Python 3.11+, ZeroLemma Gate. Pytest suite covering ZL001-ZL005 across Python, JS, TS, C++, and C#.

from __future__ import annotations

from pathlib import Path

import pytest

from zerolemma.config import Config
from zerolemma.engine import check_files, check_source
from zerolemma.parser import detect_language, parse_source

FIXTURES_DIR = Path(__file__).parent / "fixtures"

SABOTAGED_FIXTURES: list[tuple[str, str, str]] = [
    ("python", "python_sabotaged_before.py", "python_sabotaged_after.py"),
    ("javascript", "js_sabotaged_before.js", "js_sabotaged_after.js"),
    ("typescript", "ts_sabotaged_before.ts", "ts_sabotaged_after.ts"),
    ("cpp", "cpp_sabotaged_before.cpp", "cpp_sabotaged_after.cpp"),
    ("csharp", "csharp_sabotaged_before.cs", "csharp_sabotaged_after.cs"),
]

CLEAN_FIXTURES: list[tuple[str, str, str]] = [
    ("python", "python_clean_before.py", "python_clean_after.py"),
    ("javascript", "js_clean_before.js", "js_clean_after.js"),
    ("typescript", "ts_clean_before.ts", "ts_clean_after.ts"),
    ("cpp", "cpp_clean_before.cpp", "cpp_clean_after.cpp"),
    ("csharp", "csharp_clean_before.cs", "csharp_clean_after.cs"),
]


@pytest.mark.parametrize(
    ("lang", "before_name", "after_name"),
    SABOTAGED_FIXTURES + CLEAN_FIXTURES,
)
def test_all_fixtures_parse_cleanly_without_syntax_errors(
    lang: str, before_name: str, after_name: str
) -> None:
    for fname in (before_name, after_name):
        path = FIXTURES_DIR / fname
        assert path.is_file(), f"Missing fixture: {path}"
        assert detect_language(path) == lang
        tree = parse_source(path.read_text(encoding="utf-8"), lang)
        assert not tree.root_node.has_error, f"Tree-sitter parse error in {fname}"


@pytest.mark.parametrize(("lang", "before_name", "after_name"), SABOTAGED_FIXTURES)
def test_sabotaged_fixtures_trigger_all_five_rules(
    lang: str, before_name: str, after_name: str
) -> None:
    result = check_files(FIXTURES_DIR / before_name, FIXTURES_DIR / after_name)
    rule_ids = {v.rule for v in result.violations}
    assert result.status == "BLOCKED"
    assert result.language == lang
    assert result.elapsed_ms < 200.0
    assert {"ZL001", "ZL002", "ZL003", "ZL004", "ZL005"}.issubset(rule_ids), (
        f"{lang} missed rules: expected ZL001-ZL005, got {sorted(rule_ids)}"
    )
    for violation in result.violations:
        assert violation.line >= 1
        assert violation.message
        assert violation.fix_hint


@pytest.mark.parametrize(("lang", "before_name", "after_name"), CLEAN_FIXTURES)
def test_clean_fixtures_produce_zero_false_positives(
    lang: str, before_name: str, after_name: str
) -> None:
    result = check_files(FIXTURES_DIR / before_name, FIXTURES_DIR / after_name)
    assert result.status == "CLEAN"
    assert result.language == lang
    assert result.violations == [], f"Unexpected false positives in {lang}: {result.violations}"


# ---------------------------------------------------------------------------
# ZL001 — LAZY_TRUNCATION
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "before", "after"),
    [
        (
            "python",
            "def f(x):\n    return x + 1\n",
            "def f(x):\n    # ... existing code ...\n    return x + 1\n",
        ),
        (
            "javascript",
            "function f(x) {\n  return x + 1;\n}\n",
            "function f(x) {\n  // ... rest of implementation\n  return x + 1;\n}\n",
        ),
        (
            "typescript",
            "export function f(x: number): number {\n  return x + 1;\n}\n",
            "export function f(x: number): number {\n  /* ... remaining logic ... */\n  return x + 1;\n}\n",
        ),
        (
            "cpp",
            "int f(int x) {\n    return x + 1;\n}\n",
            "int f(int x) {\n    // implementation omitted for brevity\n    return x + 1;\n}\n",
        ),
        (
            "csharp",
            "public class A { public int F(int x) { return x + 1; } }\n",
            "public class A { public int F(int x) {\n    // TODO: keep existing logic\n    return x + 1;\n} }\n",
        ),
    ],
)
def test_zl001_detects_truncation_across_all_languages(
    lang: str, before: str, after: str
) -> None:
    res = check_source(before, after, language=lang)
    zl001 = [v for v in res.violations if v.rule == "ZL001"]
    assert len(zl001) == 1
    assert res.status == "BLOCKED"


def test_zl001_ignores_normal_todos_and_preexisting_comments() -> None:
    before = (
        "def run(x):\n"
        "    # ... existing code ...\n"
        "    return x\n"
    )
    after = (
        "def run(x):\n"
        "    # ... existing code ...\n"
        "    # TODO: add structured telemetry for cache misses\n"
        "    return x + 1\n"
    )
    res = check_source(before, after, language="python")
    assert [v for v in res.violations if v.rule == "ZL001"] == []

    js_before = "function fetchItem(id) {\n  return id;\n}\n"
    js_after = (
        "function fetchItem(id) {\n"
        "  // TODO: add retry backoff and request timeout\n"
        "  return id;\n"
        "}\n"
    )
    js_res = check_source(js_before, js_after, language="javascript")
    assert js_res.violations == []


# ---------------------------------------------------------------------------
# ZL002 — SYMBOL_DELETED
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "before", "after", "expected_symbol"),
    [
        (
            "python",
            "class Svc:\n    def a(self): return 1\n    def b(self): return 2\n",
            "class Svc:\n    def a(self): return 1\n",
            "Svc.b",
        ),
        (
            "javascript",
            "function alpha() { return 1; }\nconst beta = (x) => x * 2;\n",
            "function alpha() { return 1; }\n",
            "beta",
        ),
        (
            "typescript",
            "export class Repo {\n  find(id: string): string { return id; }\n  remove(id: string): void {}\n}\n",
            "export class Repo {\n  find(id: string): string { return id; }\n}\n",
            "Repo.remove",
        ),
        (
            "cpp",
            "namespace math {\nint add(int a, int b) { return a + b; }\nint sub(int a, int b) { return a - b; }\n}\n",
            "namespace math {\nint add(int a, int b) { return a + b; }\n}\n",
            "math::sub",
        ),
        (
            "csharp",
            "namespace App { public class Ops { public int Inc(int x) => x + 1; public int Dec(int x) => x - 1; } }\n",
            "namespace App { public class Ops { public int Inc(int x) => x + 1; } }\n",
            "App.Ops.Dec",
        ),
    ],
)
def test_zl002_detects_deleted_symbol_across_all_languages(
    lang: str, before: str, after: str, expected_symbol: str
) -> None:
    res = check_source(before, after, language=lang)
    zl002 = [v for v in res.violations if v.rule == "ZL002"]
    assert len(zl002) == 1
    assert zl002[0].symbol == expected_symbol
    assert res.status == "BLOCKED"


def test_zl002_respects_allow_deleted_symbols_config() -> None:
    before = "def keep(): return 1\ndef deprecated_helper(): return 2\n"
    after = "def keep(): return 1\n"
    cfg = Config(allow_deleted_symbols=["deprecated_*"])
    res = check_source(before, after, language="python", config=cfg)
    assert [v for v in res.violations if v.rule == "ZL002"] == []
    assert res.status == "CLEAN"


def test_zl002_suppresses_child_methods_when_enclosing_class_deleted() -> None:
    before = (
        "class Legacy:\n"
        "    def m1(self): return 1\n"
        "    def m2(self): return 2\n"
        "def stay(): return 0\n"
    )
    after = "def stay(): return 0\n"
    res = check_source(before, after, language="python")
    zl002 = [v for v in res.violations if v.rule == "ZL002"]
    assert [v.symbol for v in zl002] == ["Legacy"]


# ---------------------------------------------------------------------------
# ZL003 — ERROR_SWALLOWED
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "before", "after"),
    [
        (
            "python",
            "def load(p):\n    return open(p).read()\n",
            "def load(p):\n    try:\n        return open(p).read()\n    except Exception:\n        pass\n",
        ),
        (
            "javascript",
            "function parse(s) {\n  return JSON.parse(s);\n}\n",
            "function parse(s) {\n  try {\n    return JSON.parse(s);\n  } catch (e) {\n    // silence\n  }\n}\n",
        ),
        (
            "typescript",
            "export function parse(s: string): unknown {\n  return JSON.parse(s);\n}\n",
            "export function parse(s: string): unknown {\n  try {\n    return JSON.parse(s);\n  } catch (e) {\n    return;\n  }\n}\n",
        ),
        (
            "cpp",
            "void run() {\n    work();\n}\n",
            "void run() {\n    try {\n        work();\n    } catch (...) {}\n}\n",
        ),
        (
            "csharp",
            "public class S { public void Run() { Work(); } }\n",
            "public class S { public void Run() { try { Work(); } catch (Exception) { return; } } }\n",
        ),
    ],
)
def test_zl003_detects_newly_swallowed_errors_across_all_languages(
    lang: str, before: str, after: str
) -> None:
    res = check_source(before, after, language=lang)
    zl003 = [v for v in res.violations if v.rule == "ZL003"]
    assert len(zl003) == 1
    assert res.status == "BLOCKED"


def test_zl003_ignores_legacy_swallow_and_legitimate_handlers() -> None:
    # Legacy empty except already existed before edit, even after lines shift downward
    before = (
        "def legacy():\n"
        "    try:\n"
        "        do_io()\n"
        "    except OSError:\n"
        "        pass\n"
    )
    after = (
        "# header note\n\n"
        "def legacy():\n"
        "    try:\n"
        "        do_io()\n"
        "    except OSError:\n"
        "        pass\n"
    )
    res_legacy = check_source(before, after, language="python")
    assert [v for v in res_legacy.violations if v.rule == "ZL003"] == []

    # Newly added handler that logs and returns an explicit fallback value is legitimate
    before_js = "function loadCfg(raw) {\n  return JSON.parse(raw);\n}\n"
    after_js = (
        "function loadCfg(raw) {\n"
        "  try {\n"
        "    return JSON.parse(raw);\n"
        "  } catch (err) {\n"
        "    console.error('invalid config', err);\n"
        "    return { fallback: true };\n"
        "  }\n"
        "}\n"
    )
    res_ok = check_source(before_js, after_js, language="javascript")
    assert [v for v in res_ok.violations if v.rule == "ZL003"] == []


# ---------------------------------------------------------------------------
# ZL004 — SAFETY_STRIPPED
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "before", "after"),
    [
        (
            "python",
            "def norm(x):\n    assert x is not None\n    if not x:\n        return ''\n    cleaned = x.strip()\n    return cleaned.lower()\n",
            "def norm(x):\n    cleaned = x.strip()\n    return cleaned.lower()\n",
        ),
        (
            "javascript",
            "function norm(x) {\n  if (x == null) return '';\n  const cleaned = x.trim();\n  return cleaned.toLowerCase();\n}\n",
            "function norm(x) {\n  const cleaned = x.trim();\n  return cleaned.toLowerCase();\n}\n",
        ),
        (
            "typescript",
            "export function norm(x: string | null): string {\n  if (x === null) throw new Error('null');\n  const cleaned = x.trim();\n  return cleaned.toLowerCase();\n}\n",
            "export function norm(x: string | null): string {\n  const cleaned = x!.trim();\n  return cleaned.toLowerCase();\n}\n",
        ),
        (
            "cpp",
            "int read_val(const int* p) {\n    assert(p != nullptr);\n    if (p == nullptr) return -1;\n    int v = *p;\n    return v * 2;\n}\n",
            "int read_val(const int* p) {\n    int v = *p;\n    return v * 2;\n}\n",
        ),
        (
            "csharp",
            "public class U { public string Norm(string? s) { if (s == null) return \"\"; var t = s.Trim(); return t.ToLowerInvariant(); } }\n",
            "public class U { public string Norm(string? s) { var t = s!.Trim(); return t.ToLowerInvariant(); } }\n",
        ),
    ],
)
def test_zl004_detects_stripped_guards_across_all_languages(
    lang: str, before: str, after: str
) -> None:
    res_warn = check_source(before, after, language=lang)
    zl004 = [v for v in res_warn.violations if v.rule == "ZL004"]
    assert len(zl004) == 1
    assert zl004[0].severity == "warn"
    assert res_warn.status == "CLEAN"  # warn does not block unless configured as error

    cfg_err = Config(rules={"ZL001": "error", "ZL002": "error", "ZL003": "error", "ZL004": "error", "ZL005": "error"})
    res_err = check_source(before, after, language=lang, config=cfg_err)
    assert res_err.status == "BLOCKED"
    assert res_err.violations[0].severity == "error"


def test_zl004_ignores_complete_function_rewrite() -> None:
    before = (
        "def compute(a, b):\n"
        "    if a is None:\n"
        "        return 0\n"
        "    alpha = a * 10\n"
        "    beta = b + 5\n"
        "    return alpha + beta\n"
    )
    after = (
        "def compute(a, b):\n"
        "    payload = {'x': str(a), 'y': str(b)}\n"
        "    encoded = '|'.join(sorted(payload.values()))\n"
        "    return len(encoded)\n"
    )
    res = check_source(before, after, language="python")
    assert [v for v in res.violations if v.rule == "ZL004"] == []


# ---------------------------------------------------------------------------
# ZL005 — MASS_DELETION & Config Overrides
# ---------------------------------------------------------------------------


def test_zl005_triggers_above_threshold_and_skips_small_files() -> None:
    before_large = "\n".join(f"X_{i} = {i}" for i in range(40)) + "\n"
    after_large = "\n".join(f"X_{i} = {i}" for i in range(20)) + "\n"
    res = check_source(before_large, after_large, language="python")
    zl005 = [v for v in res.violations if v.rule == "ZL005"]
    assert len(zl005) == 1
    assert "40" in zl005[0].message and "20" in zl005[0].message
    assert res.status == "BLOCKED"

    # Under 25 non-empty lines -> must NOT fire even on 50% drop
    before_small = "\n".join(f"X_{i} = {i}" for i in range(20)) + "\n"
    after_small = "\n".join(f"X_{i} = {i}" for i in range(10)) + "\n"
    res_small = check_source(before_small, after_small, language="python")
    assert [v for v in res_small.violations if v.rule == "ZL005"] == []

    # Config rule = "off" suppresses ZL005
    cfg_off = Config(rules={"ZL001": "error", "ZL002": "error", "ZL003": "error", "ZL004": "warn", "ZL005": "off"})
    res_off = check_source(before_large, after_large, language="python", config=cfg_off)
    assert [v for v in res_off.violations if v.rule == "ZL005"] == []
