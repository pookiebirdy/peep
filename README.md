<!-- README.md — Markdown, peep (ZeroLemma). Concise headlines, top safety proof, distilled philosophy, and color-coded animated banners. -->

<p align="center">
  <img src="docs/assets/hero.svg" alt="peep — (••)/ local safety guard for AI coding" width="760" />
</p>

<h1 align="center">Keep every line you earned.</h1>

<p align="center">
  <em>Creation is slow. Erasure is silent.</em><br />
  <strong>peep</strong> watches every save locally in ~1ms so AI can't quietly delete functions, drop <code>// ... existing code ...</code>, or break other files.
</p>

```bash
pip install zerolemma
peep
```

> **10-second setup:** First run auto-detects your open AI (**Freebuff**, Claude Code, Cursor, Codex, etc.) — press **Enter** to connect, then **1** for Live Guard.

---

## Won't ruin your code

> *A promise asks for faith. A test earns it.*

<p align="center">
  <img src="docs/assets/proof.svg" alt="peep holding up test results: 232/232 passing, 0 false positives" width="760" />
</p>

| Check | Result |
|---|---|
| Full test suite (`pytest`) | **232 / 232 passed** (including a 1,000-line stress suite) |
| Normal real-world edits (renames, moves, bug fixes) | **50 / 50 CLEAN — 0 false positives** |
| Red-team sabotage evasions (small, medium, big) | **30 / 30 BLOCKED** |
| Revert safety | **Atomic swap** — rejected edits are always backed up to `.zerolemma/quarantine/` |

---

## Build without looking over your shoulder

> *Peace of mind is not the absence of motion — it is knowing the floor will hold.*

<p align="center">
  <img src="docs/assets/relax-coffee.svg" alt="Sit back and relax — he watches every save" width="760" />
</p>

Starts in **~125ms** (68ms warm). Clean saves stay silent. Anything destructive reverts atomically — nothing is ever lost.

---

## Stop what hides in plain sight

> *A guard that only complains is noise. A guard that names the flaw teaches the tool to fix itself.*

<p align="center">
  <img src="docs/assets/blocked.svg" alt="Slams the gate shut on silent sabotage" width="760" />
</p>

Catches silent AI shortcuts and hands the agent the exact file, line, symbol, and fix:

- **Lazy truncation** — `// ... existing code ...`, `# rest of implementation`
- **Stealth deletions** — removed functions, classes, and wiped code blocks
- **Broken callers** — cross-file call graph catches deleted or changed live signatures
- **Fake fixes &amp; tests** — newly added empty `try/catch`, `except: pass`, deleted asserts, `@skip`
- **Broken syntax** — catches missing braces/colons immediately with zero false cascades

```text
(--)|  peep  |  billing.py  |  1.1ms
[BLOCKED] 2 violation(s)  —  reverted automatically

  ERROR  ZL001  line 14   Lazy truncation placeholder ('// ... existing code ...')
  ERROR  ZL002  line 42   Deleted function 'charge_invoice' (still called by checkout.py:84)

  [A] Accept (intentional)  |  [C] Copy AI fix msg  |  [D] Details  |  [P] Pause
```

<details>
<summary><strong>See all 11 built-in rules (ZL000–ZL010)</strong></summary>

| Rule | Catches | Default |
|---|---|---|
| `ZL000` | Newly introduced syntax errors (runs first; prevents cascade noise) | `error` |
| `ZL001` | Lazy truncation comments (`// ... existing code ...`, `# unchanged`) | `error` |
| `ZL002` | Stealth deletion of functions, methods, or classes | `error` |
| `ZL003` | Newly added empty `try/except`, `except: pass`, or empty `catch {}` | `error` |
| `ZL004` | Stripped `assert`s, null checks, or early-return guards | `warn` |
| `ZL005` | Sudden mass line deletion (>30% drop on files >= 25 lines) | `error` |
| `ZL006` | Logic collapse (real function replaced with a stub or mock return) | `error` |
| `ZL007` | Test sabotage (deleted assertions, tautologies, added `skip` markers) | `error` |
| `ZL008` | Stripped decorators / auth attributes (`@login_required`, `[Authorize]`) | `warn` |
| `ZL009` | Broken cross-file call graph (deleted or signature-broken live symbol) | `error` |
| `ZL010` | Collateral block deletion (unrelated `if`/`try`/`finally` block wiped) | `warn` |

</details>

---

## Quiet during craft. Loud only when it matters.

> *The finest guardrail is invisible to honest work.*

<p align="center">
  <img src="docs/assets/typing.svg" alt="Code freely across 250 languages" width="760" />
</p>

- **Zero nagging:** AST fingerprinting detects renames and cross-file moves automatically.
- **250 languages locally:** Python, JS/TS, C/C++, C#, Go, Rust, Luau, Lua, Java, Swift, Zig, PowerShell &amp; more (`peep languages`).
- **40+ AI tools detected:** Auto-wires Freebuff, Codebuff, Claude Code, Cursor, Codex, Windsurf, Copilot, OpenClaw, Hermes &amp; Aider (`peep radar`).

---

## You hold the reins

> *Discipline serves the builder — never the reverse.*

<p align="center">
  <img src="docs/assets/pause.svg" alt="Press P anytime to let him nap" width="760" />
</p>

| Key | Action |
|---|---|
| **`P`** | Pause / Resume watching (re-baselines manual edits in ~68ms) |
| **`A`** | Accept a blocked edit if you actually meant to delete it |
| **`C`** | Copy the exact fix message to paste to any AI chat |
| **`D`** | Show full details on the last blocked edit |
| **`Q`** | Stop watching |

<details>
<summary><strong>All CLI commands, Git hooks &amp; MCP setup</strong></summary>

Every command works with both `peep` and `zl`:

```bash
peep                       # Interactive menu + 10-second AI setup
peep watch --auto-revert   # Live guard with atomic rollback + quarantine
peep watch                 # Live monitor (alert only)
peep check                 # Check modified files against Git HEAD
peep connect               # Wire Freebuff, Claude Code, Cursor, AGENTS.md
peep radar                 # Detect open & installed AI coding tools
peep languages [query]     # Search all 250 supported languages
peep mascot [name|all]     # Preview terminal animations
peep install-hook          # Install Git pre-commit hook
peep graph <symbol>        # Show repo-wide callers & callees
peep undo <file>           # Restore a prior clean snapshot
peep init                  # Generate zerolemma.toml
peep hook                  # PreToolUse / PostToolUse stdio hook
peep mcp                   # Local stdio MCP server
```

</details>

---

<p align="center">
  <em>Trust what you verify.</em> · MIT License · ZeroLemma · <code>\(••)/</code>
</p>
