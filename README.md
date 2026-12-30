<!-- README.md — Markdown, peep (ZeroLemma). Human-written README with verified philosopher quotes, ZeroLemma original, and animated SVG banners. -->

<p align="center">
  <img src="docs/assets/hero.svg" alt="peep — local safety guard for AI coding" width="760" />
</p>

<h1 align="center">Stop AI from quietly breaking your working code.</h1>

<p align="center">
  <em>Creation is slow. Erasure is silent.</em>
</p>

> *"Nothing moves faster than an AI saying 'Done!' right after replacing 80 lines with `// ... existing code ...`."* — **ZeroLemma**

**peep** runs locally in your terminal and checks every file save with Tree-sitter (~1ms, no LLM, no cloud). If an AI quietly deletes working functions, drops placeholder comments, or breaks callers in another file, peep restores your clean copy safely and hands the AI the exact line and symbol to put back.

```bash
pip install zerolemma
peep
```

First run takes about 10 seconds: peep checks which AI or game engine you have open (**Freebuff**, Claude Code, Cursor, Codex, **Roblox Studio**, **Unity**, etc.), connects it when you hit **Enter**, and starts **Live Guard** on **1**.

---

## Won't ruin your code

> *A promise asks for faith. A test earns it.*

<p align="center">
  <img src="docs/assets/proof.svg" alt="peep holding up test results: 262/262 passing, 0 false positives" width="760" />
</p>

A code guard that breaks legitimate edits is worse than no guard at all. Every rule is tested against both real refactors and deliberate sabotage before shipping:

| Check | Result |
|---|---|
| Full test suite (`pytest`) | **262 / 262 passed** (including 1,000-line stress + Roblox/Unity adversarial gauntlet) |
| Real coding edits (renames, moves, bug fixes) | **50 / 50 CLEAN, 0 false positives** |
| Adversarial evasions (small, medium, big) | **30 / 30 BLOCKED** |
| Revert safety | Atomic file swap; rejected edits are always kept in `.zerolemma/quarantine/` |

---

## Sit back while you build

> *Peace of mind is not the absence of motion. It is knowing the floor will hold.*

<p align="center">
  <img src="docs/assets/relax-coffee.svg" alt="peep sitting back in a chair drinking coffee" width="760" />
</p>

Starts in ~125ms cold (68ms warm). Clean saves stay completely quiet so your terminal isn't flooded with logs. If something gets reverted, the rejected copy is still saved in `.zerolemma/quarantine/` and you can roll back or accept any file in one keypress.

---

## Catches what slips past you

> *A guard that only complains is noise. A guard that names the flaw teaches the tool to fix itself.*

<p align="center">
  <img src="docs/assets/blocked.svg" alt="peep slamming the red gate on silent sabotage" width="760" />
</p>

What peep flags by default:

- Lazy truncation comments like `// ... existing code ...` or `# rest of implementation`
- Functions, methods, classes, or code blocks quietly deleted during an unrelated edit
- Deleted or changed signatures that break callers in other files (repo-wide SQLite call graph)
- Newly added empty `try/catch` or `except: pass` handlers, deleted test assertions, and added `@skip` markers
- Broken syntax caught first so parser errors never cause fake "deleted function" spam

```text
(--)|  peep  |  billing.py  |  1.1ms
[BLOCKED] 2 violation(s)  (reverted automatically)

  ERROR  ZL001  line 14   Lazy truncation placeholder ('// ... existing code ...')
  ERROR  ZL002  line 42   Deleted function 'charge_invoice' (still called by checkout.py:84)

  [A] Accept (intentional)  |  [C] Copy AI fix msg  |  [D] Details  |  [P] Pause
```

<details>
<summary>All 11 rules (ZL000–ZL010)</summary>

| Rule | What it checks | Default |
|---|---|---|
| `ZL000` | New syntax errors (runs first so broken syntax doesn't trigger false cascades) | `error` |
| `ZL001` | Lazy truncation comments (`// ... existing code ...`, `# unchanged`) | `error` |
| `ZL002` | Silently deleted functions, methods, or classes | `error` |
| `ZL003` | Newly added empty `try/except`, `except: pass`, or empty `catch {}` | `error` |
| `ZL004` | Removed `assert`s, null checks, or early-return guards | `warn` |
| `ZL005` | Sudden mass deletion (>30% line drop on files with 25+ lines) | `error` |
| `ZL006` | Real function gutted into a stub or hardcoded mock return | `error` |
| `ZL007` | Test sabotage (deleted assertions, `assert True` tautologies, added skips) | `error` |
| `ZL008` | Removed decorators or auth attributes (`@login_required`, `[Authorize]`) | `warn` |
| `ZL009` | Broken cross-file call graph (deleted or signature-broken live symbol) | `error` |
| `ZL010` | Unrelated sibling block (`if`/`try`/`finally`) wiped out inside a function | `warn` |

</details>

---

## Normal work stays out of your way

> *The finest guardrail is invisible to honest work.*

<p align="center">
  <img src="docs/assets/typing.svg" alt="peep typing happily at his desk" width="760" />
</p>

Structural AST fingerprinting tells the difference between renaming or moving a function across files versus quietly deleting it.

- Supports **250 languages** locally (Tree-sitter + multi-family structural engine: Python, JS/TS, C/C++, C#, Go, Rust, Luau, Lua, Java, Swift, Zig, PowerShell, and 235+ more via `peep languages`).
- Works with **Roblox Studio** (`.luau` Rojo/Argon scripts + embedded scripts inside `.rbxlx`/`.rbxmx` XML places) and **Unity** (`Assets/**/*.cs`, `[SerializeField]`, `.shader`/`.compute`, auto-skipping `Library/` and `.meta` files) via 1-click connect (`peep connect --tools roblox` / `unity`).
- Auto-detects **40+ AI tools** (`peep radar`) and wires hooks or instruction files (`knowledge.md`, `.claude/settings.local.json`, `.cursor/hooks.json`, `.cursor/rules/peep.mdc`, `AGENTS.md`) for Freebuff, Codebuff, Claude Code, Cursor, Codex, Windsurf, Copilot, OpenClaw, Hermes, and Aider.

---

## You stay in charge

> *Discipline serves the builder, never the reverse.*

<p align="center">
  <img src="docs/assets/pause.svg" alt="peep napping when paused with P" width="760" />
</p>

Doing a big manual refactor? You don't have to fight the tool:

| Key | Action |
|---|---|
| `P` | Pause or resume watching (re-baselines your manual edits in ~68ms) |
| `A` | Accept a blocked edit when you actually meant to delete it |
| `C` | Copy the exact fix message to paste into any AI chat |
| `D` | Expand full details on the last blocked edit |
| `Q` | Stop watching |

<details>
<summary>CLI commands, Git hooks &amp; MCP server</summary>

Every command works with both `peep` and `zl`:

```bash
peep                       # Interactive menu + 10-second AI setup
peep watch --auto-revert   # Live guard with atomic rollback + quarantine
peep watch                 # Alert-only monitor
peep check                 # Check modified files against Git HEAD
peep connect               # Wire Freebuff, Claude Code, Cursor, AGENTS.md
peep radar                 # Show running and installed AI coding tools
peep languages [query]     # Search all 250 supported languages
peep mascot [name|all]     # Preview terminal animations
peep install-hook          # Install Git pre-commit hook
peep graph <symbol>        # Inspect repo-wide callers and callees
peep undo <file>           # Restore an earlier snapshot from the undo journal
peep init                  # Create a zerolemma.toml config file
peep hook                  # PreToolUse / PostToolUse stdio hook
peep mcp                   # Local stdio MCP server
```

</details>

---

<p align="center">
  <em>Trust what you verify.</em> · MIT License · ZeroLemma · <code>\(••)/</code>
</p>
