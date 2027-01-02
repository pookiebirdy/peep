<!-- CONTRIBUTING.md — Markdown, peep (ZeroLemma). Local dev setup, testing, and red-team evasion submissions. -->

# Contributing to peep

Contributions, false-positive reports, and red-team bypass test cases are welcome.

## Local Development Setup

```bash
git clone https://github.com/pookiebirdy/peep.git
cd peep
pip install -e ".[dev]"
pytest -q
```

## Trying to Break peep (Red-Team Evasions)

Found a way an AI can silently break working code without triggering `ZL000–ZL010`?

1. Add a minimal `before` / `after` test case in `tests/test_redteam_evasions.py` (or open an issue with the snippet).
2. Make sure legitimate refactors still pass `tests/test_realworld_50.py` with **0 false positives**.
3. Run the full suite (`pytest -q`) before opening a PR.

## Reporting False Positives

If peep flags a legitimate edit, use the [False Positive issue template](.github/ISSUE_TEMPLATE/false_positive.md) with the exact `before` and `after` code and rule ID (`ZL000–ZL010`).
