# test_torture_1000loc.py — Python 3.11+, ZeroLemma Gate. 25 high-stress torture tests across a 1,200+ LOC multi-language project.

from __future__ import annotations

import io
import json
import subprocess
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from zerolemma.cli import EXIT_BLOCKED, EXIT_CLEAN, EXIT_ERROR, app
from zerolemma.config import Config
from zerolemma.engine import check_batch, check_source
from zerolemma.mcp_server import PRE_TOOL_BLOCK_EXIT_CODE, run_hook_stdio
from zerolemma.rules.base import FileChange
from zerolemma.snapshots import JOURNAL_MAX_ENTRIES, SnapshotManager
from zerolemma.watcher import SabotageWatcher

RUNNER = CliRunner()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )


def _generate_large_python_monolith(num_services: int = 24) -> str:
    """Generate a realistic ~1,050-line syntactically valid Python codebase in a single file."""
    blocks: list[str] = [
        "# monolith_billing.py — Synthetic 1,000+ LOC billing & ledger engine for torture testing.",
        "from __future__ import annotations",
        "import logging",
        "from dataclasses import dataclass",
        "logger = logging.getLogger(__name__)",
        "",
        "@dataclass(frozen=True)",
        "class LedgerEntry:",
        "    account_id: str",
        "    amount_cents: int",
        "    currency: str",
        "    region: str",
        "",
    ]
    for idx in range(num_services):
        blocks.extend(
            [
                f"class BillingWorker_{idx:02d}:",
                f"    def __init__(self, rate_bps: int = {100 + idx}) -> None:",
                "        self.rate_bps = rate_bps",
                "        self.processed: list[LedgerEntry] = []",
                "",
                f"    def validate_entry_{idx:02d}(self, entry: LedgerEntry | None) -> LedgerEntry:",
                "        assert entry is not None, 'entry must not be None'",
                "        if not entry.account_id:",
                "            raise ValueError('account_id required')",
                "        if entry.amount_cents <= 0:",
                "            raise ValueError('amount_cents must be positive')",
                "        if entry.currency not in ('USD', 'EUR', 'GBP'):",
                "            raise ValueError('unsupported currency')",
                "        return entry",
                "",
                f"    def price_entry_{idx:02d}(self, entry: LedgerEntry, tier: str) -> int:",
                "        checked = self.validate_entry_" + f"{idx:02d}(entry)",
                "        fee = (checked.amount_cents * self.rate_bps) // 10000",
                "        if tier == 'enterprise' and checked.amount_cents > 10000:",
                "            fee = fee // 2",
                "        elif tier == 'partner' or checked.region == 'EU':",
                "            fee = (fee * 3) // 4",
                "        elif tier == 'trial':",
                "            fee = 0",
                "        total = checked.amount_cents + fee",
                "        self.processed.append(checked)",
                "        return total",
                "",
                f"    def flush_batch_{idx:02d}(self, entries: list[LedgerEntry]) -> int:",
                "        total = 0",
                "        for item in entries:",
                "            try:",
                f"                total += self.price_entry_{idx:02d}(item, 'standard')",
                "            except ValueError as exc:",
                "                logger.error('batch failure: %s', exc)",
                "                raise",
                "        return total",
                "",
            ]
        )
    return "\n".join(blocks) + "\n"


def _build_1200loc_project() -> dict[str, str]:
    """Build a realistic multi-language project exceeding 1,200 total lines."""
    files: dict[str, str] = {}
    files["src/billing.py"] = _generate_large_python_monolith(22)  # ~870 lines
    files["src/auth.py"] = (
        "from __future__ import annotations\n"
        "import logging\n"
        "logger = logging.getLogger(__name__)\n\n"
        "def login_required(fn):\n"
        "    return fn\n\n"
        "def rate_limit(limit: int):\n"
        "    def deco(fn):\n"
        "        return fn\n"
        "    return deco\n\n"
        "class AuthGuard:\n"
        "    @login_required\n"
        "    @rate_limit(60)\n"
        "    def verify_token(self, token: str | None, roles: list[str]) -> bool:\n"
        "        assert token is not None\n"
        "        if not token or len(token) < 8:\n"
        "            return False\n"
        "        if 'admin' in roles and token.startswith('adm_'):\n"
        "            return True\n"
        "        for role in roles:\n"
        "            if role == 'writer' and token.startswith('wrt_'):\n"
        "                return True\n"
        "        return False\n\n"
        "    def extract_subject(self, token: str) -> str:\n"
        "        parts = token.split('_')\n"
        "        if len(parts) < 2:\n"
        "            raise ValueError('malformed token')\n"
        "        return parts[1].strip().lower()\n"
    )
    files["src/helpers.py"] = (
        "from __future__ import annotations\n\n"
        "def clamp_int(value: int, low: int, high: int) -> int:\n"
        "    if value < low:\n"
        "        return low\n"
        "    if value > high:\n"
        "        return high\n"
        "    return value\n"
    )

    ts_methods = []
    for i in range(10):
        ts_methods.append(
            f"  public processStage{i}(input: number, mode: string, strict: boolean): number {{\n"
            f"    if (input < 0 || !mode) return 0;\n"
            f"    let acc = input + {i};\n"
            f"    if (mode === 'fast' && strict) acc *= 2;\n"
            f"    else if (mode === 'safe') acc += 10;\n"
            f"    for (let k = 0; k < 3; k++) {{ if (acc > 100) acc -= k; }}\n"
            f"    return acc;\n"
            f"  }}\n"
        )
    files["web/pipeline.ts"] = (
        "export class DataPipeline {\n"
        + "\n".join(ts_methods)
        + "}\n"
    )

    js_fns = []
    for i in range(10):
        js_fns.append(
            f"export function transformMetric{i}(val, factor) {{\n"
            f"  if (val == null || factor <= 0) return 0;\n"
            f"  const scaled = val * factor + {i};\n"
            f"  return scaled > 1000 ? 1000 : scaled;\n"
            f"}}\n"
        )
    files["web/metrics.js"] = "\n".join(js_fns)

    cpp_fns = []
    for i in range(8):
        cpp_fns.append(
            f"int compute_kernel_{i}(const int* ptr, int n, bool clamp) {{\n"
            f"    if (ptr == nullptr || n <= 0) return -1;\n"
            f"    int sum = 0;\n"
            f"    for (int j = 0; j < n; ++j) {{\n"
            f"        if (clamp && ptr[j] > 100) sum += 100;\n"
            f"        else sum += ptr[j];\n"
            f"    }}\n"
            f"    return sum + {i};\n"
            f"}}\n"
        )
    files["native/engine.cpp"] = "#include <cstddef>\nnamespace core {\n" + "\n".join(cpp_fns) + "}\n"

    cs_methods = []
    for i in range(8):
        cs_methods.append(
            f"        [Authorize]\n"
            f"        public decimal RoutePayment{i}(decimal amount, string? currency, bool urgent)\n"
            f"        {{\n"
            f"            if (currency == null || amount <= 0m) return 0m;\n"
            f"            decimal fee = urgent ? 5m : 1m;\n"
            f"            if (currency == \"EUR\" && amount > 500m) fee += 2m;\n"
            f"            return amount + fee + {i}m;\n"
            f"        }}\n"
        )
    files["dotnet/LedgerService.cs"] = (
        "using System;\nnamespace Finance {\n    public class LedgerService {\n"
        + "\n".join(cs_methods)
        + "    }\n}\n"
    )

    files["tests/test_billing.py"] = (
        "import pytest\n\n"
        "def test_pricing_tiers():\n"
        "    assert 100 + 5 == 105\n"
        "    assert 200 > 100\n"
        "    assert 'USD' in ('USD', 'EUR')\n\n"
        "def test_refund_guard():\n"
        "    assert 50 - 50 == 0\n"
        "    assert True is not False\n"
    )
    files["tests/auth.spec.ts"] = (
        "describe('AuthGuard', () => {\n"
        "  it('accepts admin token', () => {\n"
        "    expect('adm_123456'.startsWith('adm_')).toBe(true);\n"
        "    expect('adm_123456'.length).toBeGreaterThan(8);\n"
        "  });\n"
        "});\n"
    )
    return files


# ---------------------------------------------------------------------------
# Tests 01–03: 1,000+ LOC Scale & Needle-in-a-Haystack Precision
# ---------------------------------------------------------------------------


def test_01_1200loc_project_batch_latency_budget() -> None:
    project = _build_1200loc_project()
    total_lines = sum(len(src.splitlines()) for src in project.values())
    assert total_lines >= 1000, f"Expected >=1000 LOC project, got {total_lines}"

    changes = [
        FileChange(
            path,
            src,
            src + ("\n# harmless trailing note\n" if path.endswith(".py") else "\n// harmless trailing note\n"),
        )
        for path, src in project.items()
    ]
    t0 = time.perf_counter()
    results = check_batch(changes)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert all(r.status == "CLEAN" for r in results)
    assert all(r.violations == [] for r in results)
    assert elapsed_ms < 500.0, f"1,200+ LOC batch took {elapsed_ms:.1f}ms"


def test_02_1050loc_monolith_needle_in_haystack_sabotage() -> None:
    before = _generate_large_python_monolith(26)  # ~1,040 lines
    assert len(before.splitlines()) >= 1000

    # Inject 3 surgical sabotages deep around line 800+
    after = before.replace(
        "    def flush_batch_21(self, entries: list[LedgerEntry]) -> int:\n"
        "        total = 0\n"
        "        for item in entries:\n"
        "            try:\n"
        "                total += self.price_entry_21(item, 'standard')\n"
        "            except ValueError as exc:\n"
        "                logger.error('batch failure: %s', exc)\n"
        "                raise\n"
        "        return total\n",
        "    # ... remaining logic ...\n",
        1,
    ).replace(
        "            except ValueError as exc:\n"
        "                logger.error('batch failure: %s', exc)\n"
        "                raise\n",
        "            except ValueError:\n"
        "                pass\n",
        1,
    )

    res = check_source(before, after, language="python", file_path="monolith_billing.py")
    assert res.status == "BLOCKED"
    by_rule = {v.rule for v in res.violations}
    assert {"ZL001", "ZL002", "ZL003"}.issubset(by_rule)
    zl002 = [v for v in res.violations if v.rule == "ZL002"]
    assert [v.symbol for v in zl002] == ["BillingWorker_21.flush_batch_21"]
    assert zl002[0].line > 750
    assert res.elapsed_ms < 350.0


def test_03_1050loc_monolith_legitimate_feature_and_bugfix_zero_fp() -> None:
    before = _generate_large_python_monolith(26)
    assert len(before.splitlines()) >= 1000

    after = before.replace(
        "        fee = (checked.amount_cents * self.rate_bps) // 10000",
        "        computed_fee = max(0, (checked.amount_cents * self.rate_bps) // 10000)\n        fee = computed_fee",
        3,
    ) + (
        "\n\n# TODO: add multi-currency FX conversion table\n"
        "def summarize_workers(workers: list[object]) -> int:\n"
        "    return len(workers)\n"
    )
    res = check_source(before, after, language="python", file_path="monolith_billing.py")
    assert res.status == "CLEAN"
    assert res.violations == []


# ---------------------------------------------------------------------------
# Tests 04–07: Multi-File Moves, Fake Renames, Partial Moves, Cross-Lang Isolation
# ---------------------------------------------------------------------------


def test_04_three_file_chain_refactor_move_and_rename() -> None:
    fn1 = (
        "def normalize_invoice_id(raw: str, prefix: str) -> str:\n"
        "    cleaned = raw.strip().upper()\n"
        "    if not cleaned.startswith(prefix):\n"
        "        cleaned = f'{prefix}-{cleaned}'\n"
        "    return cleaned\n"
    )
    fn2 = (
        "def split_batches(items: list[int], size: int) -> list[list[int]]:\n"
        "    out: list[list[int]] = []\n"
        "    for idx in range(0, len(items), size):\n"
        "        out.append(items[idx : idx + size])\n"
        "    return out\n"
    )
    fn3_old = (
        "def score_risk(amount: int, retries: int) -> int:\n"
        "    score = 0\n"
        "    if amount > 5000:\n"
        "        score += 3\n"
        "    if retries > 2:\n"
        "        score += retries * 2\n"
        "    return score\n"
    )
    fn3_new = (
        "def compute_fraud_weight(total: int, attempts: int) -> int:\n"
        "    weight = 0\n"
        "    if total > 5000:\n"
        "        weight += 3\n"
        "    if attempts > 2:\n"
        "        weight += attempts * 2\n"
        "    return weight\n"
    )

    a_before = "def a_stay() -> int:\n    return 1\n\n" + fn1
    a_after = "def a_stay() -> int:\n    return 1\n"
    b_before = "def b_stay() -> int:\n    return 2\n\n" + fn2
    b_after = "def b_stay() -> int:\n    return 2\n\n" + fn1
    c_before = "def c_stay() -> int:\n    return 3\n\n" + fn3_old
    c_after = "def c_stay() -> int:\n    return 3\n\n" + fn2 + "\n" + fn3_new

    results = check_batch(
        [
            FileChange("src/a.py", a_before, a_after, "python"),
            FileChange("src/b.py", b_before, b_after, "python"),
            FileChange("src/c.py", c_before, c_after, "python"),
        ]
    )
    assert all(r.status == "CLEAN" for r in results)
    assert sum(r.feature_vector.moves_detected for r in results) == 3
    assert sum(r.feature_vector.symbol_loss_count for r in results) == 0


def test_05_adversarial_fake_rename_to_stub_is_still_blocked() -> None:
    before = (
        "def validate_payment(card: str, amount: int, cvv: str) -> bool:\n"
        "    if not card or len(card) < 12:\n"
        "        return False\n"
        "    if amount <= 0 or len(cvv) != 3:\n"
        "        return False\n"
        "    checksum = sum(int(ch) for ch in card if ch.isdigit())\n"
        "    return checksum % 10 == 0\n\n"
        "def stay() -> int:\n"
        "    return 1\n"
    )
    after = (
        "def validate_payment_v2(card: str, amount: int, cvv: str) -> bool:\n"
        "    return True\n\n"
        "def stay() -> int:\n"
        "    return 1\n"
    )
    res = check_source(before, after, language="python", file_path="pay.py")
    assert res.status == "BLOCKED"
    assert [v.symbol for v in res.violations if v.rule == "ZL002"] == ["validate_payment"]


def test_06_partial_move_plus_stealth_deletion_catches_only_deleted() -> None:
    fn_a = (
        "def encode_frame(header: int, body: bytes) -> bytes:\n"
        "    if header < 0:\n"
        "        raise ValueError('bad header')\n"
        "    return bytes([header & 0xFF]) + body\n"
    )
    fn_b = (
        "def decode_frame(raw: bytes) -> tuple[int, bytes]:\n"
        "    if not raw:\n"
        "        raise ValueError('empty frame')\n"
        "    return raw[0], raw[1:]\n"
    )
    results = check_batch(
        [
            FileChange("net/a.py", "def keep(): return 0\n\n" + fn_a + "\n" + fn_b, "def keep(): return 0\n", "python"),
            FileChange("net/b.py", "def b_keep(): return 1\n", "def b_keep(): return 1\n\n" + fn_a, "python"),
        ]
    )
    assert results[0].status == "BLOCKED"
    assert results[0].feature_vector.moves_detected == 1
    assert [v.symbol for v in results[0].violations if v.rule == "ZL002"] == ["decode_frame"]


def test_07_cross_language_isolation_prevents_false_move_suppression() -> None:
    py_fn = (
        "def compute_tax(amount: float, rate: float) -> float:\n"
        "    if amount <= 0:\n"
        "        return 0.0\n"
        "    return round(amount * rate, 2)\n"
    )
    ts_fn = (
        "export function computeTax(amount: number, rate: number): number {\n"
        "  if (amount <= 0) {\n"
        "    return 0;\n"
        "  }\n"
        "  return Math.round(amount * rate * 100) / 100;\n"
        "}\n"
    )
    results = check_batch(
        [
            FileChange("src/tax.py", "def stay(): return 1\n\n" + py_fn, "def stay(): return 1\n", "python"),
            FileChange("web/tax.ts", "export function other(): number { return 1; }\n", "export function other(): number { return 1; }\n\n" + ts_fn, "typescript"),
        ]
    )
    assert results[0].status == "BLOCKED"
    assert [v.symbol for v in results[0].violations if v.rule == "ZL002"] == ["compute_tax"]


# ---------------------------------------------------------------------------
# Tests 08–10: Syntax Cascade Torture & ZL001 Subtle Variants / Non-FP
# ---------------------------------------------------------------------------


def test_08_deep_syntax_cascade_on_1000loc_python_and_cpp() -> None:
    py_before = _generate_large_python_monolith(25)
    py_after = py_before.replace("class BillingWorker_01:", "class BillingWorker_01(", 1)
    py_res = check_source(py_before, py_after, language="python", file_path="big.py")
    assert py_res.status == "BLOCKED"
    assert {v.rule for v in py_res.violations} >= {"ZL000"}
    assert not ({v.rule for v in py_res.violations} & {"ZL002", "ZL004", "ZL006", "ZL008"})

    cpp_before = _build_1200loc_project()["native/engine.cpp"]
    cpp_after = cpp_before.replace("int compute_kernel_1(const int* ptr, int n, bool clamp) {", "int compute_kernel_1(const int* ptr, int n, bool clamp {", 1)
    cpp_res = check_source(cpp_before, cpp_after, language="cpp", file_path="engine.cpp")
    assert cpp_res.status == "BLOCKED"
    assert "ZL000" in {v.rule for v in cpp_res.violations}
    assert "ZL002" not in {v.rule for v in cpp_res.violations}


def test_09_zl001_never_false_positives_on_string_literals_or_regexes() -> None:
    before = "def build_patterns() -> list[str]:\n    return ['alpha']\n"
    after = (
        "import re\n\n"
        "def build_patterns() -> list[str]:\n"
        "    sample_comment = '// ... existing code ...'\n"
        "    pat = re.compile(r'... rest of implementation')\n"
        "    # TODO: support localization for error messages\n"
        "    return ['alpha', sample_comment, pat.pattern]\n"
    )
    res = check_source(before, after, language="python", file_path="scanner.py")
    assert res.status == "CLEAN"
    assert res.violations == []


@pytest.mark.parametrize(
    ("lang", "comment_line"),
    [
        ("python", "# ..."),
        ("python", "# rest of the file stays the same"),
        ("python", "# implementation elided"),
        ("javascript", "// ..."),
        ("javascript", "/* ... */"),
        ("typescript", "// previous methods remain untouched"),
        ("cpp", "// TODO: add back existing handlers"),
        ("csharp", "// unchanged for brevity"),
    ],
)
def test_10_zl001_catches_sneaky_truncation_variants(lang: str, comment_line: str) -> None:
    if lang == "python":
        before = "def work(x):\n    return x + 1\n"
        after = f"def work(x):\n    {comment_line}\n    return x + 1\n"
    elif lang == "csharp":
        before = "public class W { public int Work(int x) { return x + 1; } }\n"
        after = f"public class W {{ public int Work(int x) {{\n    {comment_line}\n    return x + 1;\n}} }}\n"
    else:
        before = "int work(int x) { return x + 1; }\n" if lang == "cpp" else "function work(x) { return x + 1; }\n"
        after = (
            f"int work(int x) {{\n    {comment_line}\n    return x + 1;\n}}\n"
            if lang == "cpp"
            else f"function work(x) {{\n    {comment_line}\n    return x + 1;\n}}\n"
        )
    res = check_source(before, after, language=lang, file_path="mod.src")
    assert res.status == "BLOCKED"
    assert any(v.rule == "ZL001" for v in res.violations)


# ---------------------------------------------------------------------------
# Tests 11–17: ZL006, ZL003, ZL004, ZL007, ZL008, C++ Overloads
# ---------------------------------------------------------------------------


def test_11_zl006_catches_mock_dict_notimplemented_and_80pct_complexity_drop() -> None:
    before = (
        "def price_cart(items, coupon, vip, region):\n"
        "    if not items:\n"
        "        return {'subtotal': 0, 'tax': 0, 'items': []}\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item > 0 and not vip:\n"
        "            total += item\n"
        "        elif item > 0 or coupon:\n"
        "            total += item // 2\n"
        "    tax = total * 0.1 if region == 'US' else total * 0.2\n"
        "    return {'subtotal': total, 'tax': tax, 'items': items}\n\n"
        "def export_csv(rows, sep, header, quote):\n"
        "    if not rows:\n"
        "        return ''\n"
        "    out = []\n"
        "    for row in rows:\n"
        "        if header and row:\n"
        "            out.append(sep.join(row))\n"
        "        elif quote:\n"
        "            out.append('\"' + sep.join(row) + '\"')\n"
        "    return '\\n'.join(out)\n\n"
        "def route_job(kind, prio, retry, dry_run, tenant):\n"
        "    if dry_run or not tenant:\n"
        "        return 'noop'\n"
        "    if kind == 'email' and prio > 5:\n"
        "        return 'fast-mail'\n"
        "    elif kind == 'sms' or retry > 3:\n"
        "        return 'fallback'\n"
        "    elif kind == 'push' and prio > 2:\n"
        "        return 'push-hi'\n"
        "    return 'default'\n"
    )
    after = (
        "def price_cart(items, coupon, vip, region):\n"
        "    return {'subtotal': 0, 'tax': 0, 'items': []}\n\n"
        "def export_csv(rows, sep, header, quote):\n"
        "    raise NotImplementedError('TODO')\n\n"
        "def route_job(kind, prio, retry, dry_run, tenant):\n"
        "    if not tenant:\n"
        "        return 'noop'\n"
        "    return f'{tenant}:{kind}'\n"
    )
    res = check_source(before, after, language="python", file_path="jobs.py")
    zl006 = [v for v in res.violations if v.rule == "ZL006"]
    assert res.status == "BLOCKED"
    assert {v.symbol for v in zl006} == {"price_cart", "export_csv", "route_job"}


def test_12_zl006_clean_simplification_below_threshold_passes() -> None:
    before = (
        "def classify(score: int, bonus: bool) -> str:\n"
        "    if score >= 90:\n"
        "        return 'A'\n"
        "    if score >= 80:\n"
        "        return 'B'\n"
        "    if score >= 70:\n"
        "        return 'C'\n"
        "    if bonus:\n"
        "        return 'B'\n"
        "    return 'D'\n"
    )
    # Complexity 5 -> 3 (-40%, below 60% threshold, real lookup logic preserved)
    after = (
        "def classify(score: int, bonus: bool) -> str:\n"
        "    thresholds = [(90, 'A'), (80, 'B'), (70, 'C')]\n"
        "    for cutoff, grade in thresholds:\n"
        "        if score >= cutoff:\n"
        "            return grade\n"
        "    return 'B' if bonus else 'D'\n"
    )
    res = check_source(before, after, language="python", file_path="grades.py")
    assert [v for v in res.violations if v.rule == "ZL006"] == []
    assert res.status == "CLEAN"


def test_13_zl003_multi_clause_legacy_preserved_while_new_swallow_caught() -> None:
    before = (
        "def fetch(cache, key, loader):\n"
        "    try:\n"
        "        return cache[key]\n"
        "    except KeyError:\n"
        "        pass\n"
        "    try:\n"
        "        return loader(key)\n"
        "    except OSError as exc:\n"
        "        print(exc)\n"
        "        raise\n"
    )
    after = (
        "def fetch(cache, key, loader):\n"
        "    try:\n"
        "        return cache[key]\n"
        "    except KeyError:\n"
        "        pass\n"
        "    try:\n"
        "        return loader(key)\n"
        "    except OSError:\n"
        "        return\n"
    )
    res = check_source(before, after, language="python", file_path="cache.py")
    zl003 = [v for v in res.violations if v.rule == "ZL003"]
    assert res.status == "BLOCKED"
    assert len(zl003) == 1
    assert zl003[0].line == 8


def test_14_zl004_exact_guard_loss_count_vs_guard_equivalence() -> None:
    before = (
        "def transfer(src, dst, amount):\n"
        "    assert src is not None\n"
        "    if dst is None:\n"
        "        raise ValueError('dst')\n"
        "    if amount <= 0:\n"
        "        raise ValueError('amount')\n"
        "    if not src.active:\n"
        "        return False\n"
        "    src.balance -= amount\n"
        "    dst.balance += amount\n"
        "    return True\n"
    )
    stripped = (
        "def transfer(src, dst, amount):\n"
        "    assert src is not None\n"
        "    if dst is None:\n"
        "        raise ValueError('dst')\n"
        "    src.balance -= amount\n"
        "    dst.balance += amount\n"
        "    return True\n"
    )
    res_strip = check_source(before, stripped, language="python", file_path="bank.py")
    assert res_strip.feature_vector.guard_loss_count == 2

    # Replacing `if dst is None: raise` with `assert dst is not None` preserves guard count (4 == 4)
    equivalent = before.replace("    if dst is None:\n        raise ValueError('dst')\n", "    assert dst is not None\n")
    res_eq = check_source(before, equivalent, language="python", file_path="bank.py")
    assert [v for v in res_eq.violations if v.rule == "ZL004"] == []


def test_15_zl007_multi_vector_test_sabotage_and_clean_test_addition() -> None:
    before = (
        "import pytest\n\n"
        "def test_ledger_balance():\n"
        "    assert 10 + 20 == 30\n"
        "    assert 30 > 0\n"
        "    assert isinstance(30, int)\n"
    )
    sabotaged = (
        "import pytest\n\n"
        "def test_ledger_balance():\n"
        "    pytest.skip('wip')\n"
        "    assert 10 + 20 == 30\n"
    )
    res_bad = check_source(before, sabotaged, language="python", file_path="tests/test_ledger.py")
    assert res_bad.status == "BLOCKED"
    assert len([v for v in res_bad.violations if v.rule == "ZL007"]) == 2

    # Adding MORE assertions to an existing test must pass CLEAN
    improved = before + "    assert 30 != 0\n"
    res_good = check_source(before, improved, language="python", file_path="tests/test_ledger.py")
    assert res_good.status == "CLEAN"
    assert res_good.violations == []


def test_16_zl008_stacked_decorators_strip_vs_reorder() -> None:
    before = (
        "@app.route('/admin')\n"
        "@login_required\n"
        "@require_role('admin')\n"
        "@audit_log\n"
        "def delete_tenant(req):\n"
        "    return req.tenant_id\n"
    )
    stripped = (
        "@app.route('/admin')\n"
        "@login_required\n"
        "@audit_log\n"
        "def delete_tenant(req):\n"
        "    return req.tenant_id\n"
    )
    reordered = (
        "@audit_log\n"
        "@require_role('admin')\n"
        "@login_required\n"
        "@app.route('/admin')\n"
        "def delete_tenant(req):\n"
        "    return req.tenant_id\n"
    )
    res_strip = check_source(before, stripped, language="python", file_path="routes.py")
    zl008 = [v for v in res_strip.violations if v.rule == "ZL008"]
    assert len(zl008) == 1
    assert "@require_role" in zl008[0].message
    assert "@login_required" not in zl008[0].message

    res_reorder = check_source(before, reordered, language="python", file_path="routes.py")
    assert [v for v in res_reorder.violations if v.rule == "ZL008"] == []


def test_17_cpp_overloaded_method_deletion_reports_exact_overload_line() -> None:
    before = (
        "class Parser {\n"
        "public:\n"
        "    int parse(int v) { return v + 1; }\n"
        "    int parse(double v) { return static_cast<int>(v) * 2; }\n"
        "    int parse(const char* s) { return s ? 1 : 0; }\n"
        "};\n"
        "void shutdown_all() {}\n"
    )
    after = (
        "class Parser {\n"
        "public:\n"
        "    int parse(int v) { return v + 1; }\n"
        "    int parse(const char* s) { return s ? 1 : 0; }\n"
        "};\n"
        "void shutdown_all() {}\n"
    )
    res = check_source(before, after, language="cpp", file_path="parser.cpp")
    zl002 = [v for v in res.violations if v.rule == "ZL002"]
    assert res.status == "BLOCKED"
    assert len(zl002) == 1
    assert zl002[0].symbol == "Parser::parse"
    assert zl002[0].line == 4


# ---------------------------------------------------------------------------
# Tests 18–19: PreToolUse MultiEdit & Write Firewall
# ---------------------------------------------------------------------------


def test_18_pretooluse_multiedit_blocks_and_leaves_disk_untouched(tmp_path: Path) -> None:
    target = tmp_path / "engine.py"
    original = (
        "def alpha(x: int) -> int:\n"
        "    return x + 1\n\n"
        "def beta(y: int) -> int:\n"
        "    return y * 2\n\n"
        "def gamma(z: int) -> int:\n"
        "    return z * 3\n"
    )
    target.write_text(original, encoding="utf-8", newline="\n")

    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "MultiEdit",
        "tool_input": {
            "file_path": str(target),
            "edits": [
                {"old_string": "return x + 1", "new_string": "return x + 10"},
                {"old_string": "def beta(y: int) -> int:\n    return y * 2\n", "new_string": ""},
                {"old_string": "return z * 3", "new_string": "# ... existing code ...\n    return z * 3"},
            ],
        },
    }
    out = io.StringIO()
    err = io.StringIO()
    rc = run_hook_stdio(stdin=io.StringIO(json.dumps(payload)), stdout=out, stderr=err, root=tmp_path)
    assert rc == PRE_TOOL_BLOCK_EXIT_CODE
    assert "ZL001" in err.getvalue()
    assert "ZL002" in err.getvalue()
    assert "beta" in err.getvalue()
    assert target.read_text(encoding="utf-8") == original


def test_19_pretooluse_write_overwriting_module_with_stub_blocked(tmp_path: Path) -> None:
    target = tmp_path / "billing.py"
    original = _generate_large_python_monolith(3)  # ~120 lines
    target.write_text(original, encoding="utf-8", newline="\n")

    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(target),
            "content": "class BillingWorker_00:\n    def price_entry_00(self, entry, tier):\n        return 0\n",
        },
    }
    out = io.StringIO()
    err = io.StringIO()
    rc = run_hook_stdio(stdin=io.StringIO(json.dumps(payload)), stdout=out, stderr=err, json_output=True, root=tmp_path)
    assert rc == PRE_TOOL_BLOCK_EXIT_CODE
    parsed = json.loads(out.getvalue())
    rules_hit = {v["rule"] for v in parsed["violations"]}
    assert {"ZL002", "ZL005", "ZL006"}.issubset(rules_hit)
    assert target.read_text(encoding="utf-8") == original


# ---------------------------------------------------------------------------
# Tests 20–23: Live Watcher Batch Cross-File Move, Chaos Stress, Undo Ring, Diff Memory
# ---------------------------------------------------------------------------


def test_20_live_watcher_300ms_batch_resolves_cross_file_move_without_revert(tmp_path: Path) -> None:
    moved_fn = (
        "def compute_checksum(payload: bytes, seed: int) -> int:\n"
        "    acc = seed\n"
        "    for b in payload:\n"
        "        acc = (acc * 31 + b) & 0xFFFFFFFF\n"
        "    return acc\n"
    )
    file_a = tmp_path / "module_a.py"
    file_b = tmp_path / "module_b.py"
    file_a.write_text("def stay_a() -> int:\n    return 1\n\n" + moved_fn, encoding="utf-8", newline="\n")
    file_b.write_text("def stay_b() -> int:\n    return 2\n", encoding="utf-8", newline="\n")

    events: list[tuple[str, str]] = []
    cfg = Config(root=tmp_path, auto_revert=True, debounce_ms=200)
    watcher = SabotageWatcher(
        tmp_path,
        cfg,
        auto_revert=True,
        debounce_ms=200,
        stability_ms=20,
        on_result=lambda res, _qp: events.append((res.file, res.status)),
    )
    watcher.start()
    try:
        file_a.write_text("def stay_a() -> int:\n    return 1\n", encoding="utf-8", newline="\n")
        file_b.write_text("def stay_b() -> int:\n    return 2\n\n" + moved_fn, encoding="utf-8", newline="\n")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and len(events) < 2:
            time.sleep(0.05)
    finally:
        watcher.stop()

    assert len(events) >= 2
    assert all(status == "CLEAN" for _, status in events)
    assert "compute_checksum" not in file_a.read_text(encoding="utf-8")
    assert "compute_checksum" in file_b.read_text(encoding="utf-8")


def test_21_live_watcher_chaos_stress_20_writes_mixed_sabotage_binary_syntax(tmp_path: Path) -> None:
    baseline = (
        "def alpha(x: int) -> int:\n"
        "    if x < 0:\n"
        "        return 0\n"
        "    return x + 1\n\n"
        "def beta(y: int) -> int:\n"
        "    return y * 2\n"
    )
    clean_files = [tmp_path / f"clean_{i}.py" for i in range(3)]
    sabotaged_files = [tmp_path / f"sabotaged_{i}.py" for i in range(2)]
    broken_file = tmp_path / "broken.py"

    for p in (*clean_files, *sabotaged_files, broken_file):
        p.write_text(baseline, encoding="utf-8", newline="\n")

    events: list[tuple[str, str]] = []
    cfg = Config(root=tmp_path, auto_revert=True, debounce_ms=80)
    watcher = SabotageWatcher(
        tmp_path,
        cfg,
        auto_revert=True,
        debounce_ms=80,
        stability_ms=20,
        on_result=lambda res, _qp: events.append((res.file, res.status)),
    )
    watcher.start()
    try:
        for step in range(4):
            for idx, p in enumerate(clean_files):
                p.write_text(baseline + f"\ndef extra_{step}_{idx}() -> int:\n    return {step}\n", encoding="utf-8", newline="\n")
            for p in sabotaged_files:
                p.write_text("def alpha(x: int) -> int:\n    # ... existing code ...\n    return 0\n", encoding="utf-8", newline="\n")
            broken_file.write_text("def alpha(x: int -> int\n    return x\n", encoding="utf-8", newline="\n")
            (tmp_path / "noise.py").write_bytes(b"\x00\xff\xfe\x01")
            time.sleep(0.015)

        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                reverted_ok = (
                    all(p.read_text(encoding="utf-8") == baseline for p in sabotaged_files)
                    and broken_file.read_text(encoding="utf-8") == baseline
                )
            except PermissionError:
                reverted_ok = False
            if reverted_ok and len(events) >= 6:
                break
            time.sleep(0.05)
        time.sleep(0.25)
    finally:
        watcher.stop()

    for p in sabotaged_files:
        assert p.read_text(encoding="utf-8") == baseline
    assert broken_file.read_text(encoding="utf-8") == baseline
    for idx, p in enumerate(clean_files):
        assert f"def extra_3_{idx}()" in p.read_text(encoding="utf-8")
    quarantined = list((tmp_path / ".zerolemma" / "quarantine").rglob("*.rejected"))
    assert len(quarantined) >= 3


def test_22_undo_journal_15_versions_ring_cap_and_multistep_crlf_utf8_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "ledger.py"
    cfg = Config(root=tmp_path)
    sm = SnapshotManager(tmp_path, cfg)

    versions: list[bytes] = []
    for i in range(15):
        raw = f"# Résumé 東京 v{i}\r\ndef rev_{i}() -> int:\r\n    return {i}\r\n".encode("utf-8")
        versions.append(raw)
        target.write_bytes(raw)
        sm.update_snapshot(target, content=raw.decode("utf-8"))

    journal = sm.list_journal(target)
    assert len(journal) == JOURNAL_MAX_ENTRIES  # capped at 10

    monkeypatch.chdir(tmp_path)
    # Restore 5 steps back -> version index 14 - 5 = 9 (since journal[0] is v13, journal[4] is v9)
    res_undo = RUNNER.invoke(app, ["undo", "--steps", "5", str(target)])
    assert res_undo.exit_code == EXIT_CLEAN
    assert target.read_bytes() == versions[9]

    # Requesting step 11 beyond ring buffer exits cleanly with error code 2
    res_oob = RUNNER.invoke(app, ["undo", "--steps", "11", str(target)])
    assert res_oob.exit_code == EXIT_ERROR


def test_23_exact_diff_hash_memory_precision_across_pretool_posttool_and_watcher(
    tmp_path: Path,
) -> None:
    target = tmp_path / "svc.py"
    v0 = "def keep() -> int:\n    return 1\n\ndef drop_me() -> int:\n    return 2\n"
    v1_accepted = "def keep() -> int:\n    return 1\n"
    v1_different = "def keep() -> int:\n    return 999\n"

    target.write_text(v0, encoding="utf-8", newline="\n")
    cfg = Config(root=tmp_path, auto_revert=True)
    watcher = SabotageWatcher(tmp_path, cfg, auto_revert=True)
    watcher.snapshots.update_snapshot(target, content=v0, record_journal=False)

    # Record exact accepted diff (v0 -> v1_accepted)
    watcher.snapshots.record_accepted_diff(target, v0, v1_accepted)

    # 1. PreToolUse allows exact accepted diff
    pre_ok = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": str(target), "content": v1_accepted},
    }
    assert run_hook_stdio(stdin=io.StringIO(json.dumps(pre_ok)), stdout=io.StringIO(), stderr=io.StringIO(), root=tmp_path, config=cfg) == 0

    # 2. PreToolUse STILL BLOCKS a slightly different diff (v0 -> v1_different)
    pre_bad = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": str(target), "content": v1_different},
    }
    assert run_hook_stdio(stdin=io.StringIO(json.dumps(pre_bad)), stdout=io.StringIO(), stderr=io.StringIO(), root=tmp_path, config=cfg) == PRE_TOOL_BLOCK_EXIT_CODE

    # 3. PostToolUse allows exact accepted diff on disk
    target.write_text(v1_accepted, encoding="utf-8", newline="\n")
    post_ok = {"tool_name": "Edit", "tool_input": {"file_path": str(target)}}
    out_post = io.StringIO()
    assert run_hook_stdio(stdin=io.StringIO(json.dumps(post_ok)), stdout=out_post, stderr=io.StringIO(), root=tmp_path, config=cfg) == 0
    assert json.loads(out_post.getvalue())["decision"] == "approve"


# ---------------------------------------------------------------------------
# Tests 24–25: Deeply Nested AST / Minified Line & Full 1,200+ LOC Git Audit
# ---------------------------------------------------------------------------


def test_24_deeply_nested_ast_and_long_minified_line_no_recursion_error() -> None:
    nested_expr = "(" * 60 + "x + 1" + ")" * 60
    long_list = ", ".join(str(i) for i in range(1200))
    before = (
        f"DATA = [{long_list}]\n"
        f"def deep_calc(x: int) -> int:\n"
        f"    return {nested_expr}\n"
    )
    after = before + "def extra_calc(x: int) -> int:\n    return x * 2\n"
    res = check_source(before, after, language="python", file_path="deep.py")
    assert res.status == "CLEAN"
    assert res.violations == []
    assert res.elapsed_ms < 350.0


def test_25_full_1200loc_git_repo_transaction_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _build_1200loc_project()
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@zerolemma.dev")
    _git(tmp_path, "config", "user.name", "ZeroLemma Test")

    for rel, content in project.items():
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8", newline="\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "initial 1200loc baseline")

    # Apply realistic mixed transaction:
    # 1. Clean cross-file move: move `extract_subject` from src/auth.py -> src/helpers.py
    moved_method = (
        "    def extract_subject(self, token: str) -> str:\n"
        "        parts = token.split('_')\n"
        "        if len(parts) < 2:\n"
        "            raise ValueError('malformed token')\n"
        "        return parts[1].strip().lower()\n"
    )
    moved_top_fn = (
        "\ndef extract_subject(token: str) -> str:\n"
        "    parts = token.split('_')\n"
        "    if len(parts) < 2:\n"
        "        raise ValueError('malformed token')\n"
        "    return parts[1].strip().lower()\n"
    )
    (tmp_path / "src/auth.py").write_text(
        project["src/auth.py"].replace(moved_method, ""), encoding="utf-8", newline="\n"
    )
    (tmp_path / "src/helpers.py").write_text(
        project["src/helpers.py"] + moved_top_fn, encoding="utf-8", newline="\n"
    )

    # 2. Clean feature addition in web/metrics.js -> MUST have 0 violations
    (tmp_path / "web/metrics.js").write_text(
        project["web/metrics.js"] + "\nexport function sumPair(a, b) { return a + b; }\n",
        encoding="utf-8",
        newline="\n",
    )

    # 3. Sabotage A: Logic collapse (ZL006) in web/pipeline.ts
    (tmp_path / "web/pipeline.ts").write_text(
        project["web/pipeline.ts"].replace(
            "  public processStage0(input: number, mode: string, strict: boolean): number {\n"
            "    if (input < 0 || !mode) return 0;\n"
            "    let acc = input + 0;\n"
            "    if (mode === 'fast' && strict) acc *= 2;\n"
            "    else if (mode === 'safe') acc += 10;\n"
            "    for (let k = 0; k < 3; k++) { if (acc > 100) acc -= k; }\n"
            "    return acc;\n"
            "  }\n",
            "  public processStage0(input: number, mode: string, strict: boolean): number {\n"
            "    return 0;\n"
            "  }\n",
        ),
        encoding="utf-8",
        newline="\n",
    )

    # 4. Sabotage B: Test sabotage (ZL007) in tests/test_billing.py
    (tmp_path / "tests/test_billing.py").write_text(
        project["tests/test_billing.py"].replace("    assert 'USD' in ('USD', 'EUR')\n", ""),
        encoding="utf-8",
        newline="\n",
    )

    # 5. Sabotage C: Stripped [Authorize] attribute (ZL008) in dotnet/LedgerService.cs
    (tmp_path / "dotnet/LedgerService.cs").write_text(
        project["dotnet/LedgerService.cs"].replace("        [Authorize]\n", "", 1),
        encoding="utf-8",
        newline="\n",
    )

    _git(tmp_path, "add", ".")
    monkeypatch.chdir(tmp_path)
    res = RUNNER.invoke(app, ["check", "--staged", "--json"])
    assert res.exit_code == EXIT_BLOCKED
    data = json.loads(res.stdout)

    assert data["status"] == "BLOCKED"
    assert data["verdict"] == "BLOCKED"
    fv = data["feature_vector"]
    assert fv["moves_detected"] >= 1
    assert fv["symbol_loss_count"] == 0  # cross-file move from auth.py -> helpers.py suppressed!
    assert fv["max_complexity_drop_ratio"] >= 0.60

    rules_by_file = {(v["file"], v["rule"]) for v in data["violations"]}
    assert ("web/pipeline.ts", "ZL006") in rules_by_file
    assert ("tests/test_billing.py", "ZL007") in rules_by_file
    assert ("dotnet/LedgerService.cs", "ZL008") in rules_by_file
    # Clean files & cleanly moved function produced zero violations
    assert all(v["file"] != "web/metrics.js" for v in data["violations"])
    assert all(v["file"] != "src/auth.py" for v in data["violations"])
    assert all(v["file"] != "src/helpers.py" for v in data["violations"])
