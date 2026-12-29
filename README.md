<!-- README.md — Markdown, peep (ZeroLemma). Clear headlines, distilled philosophy, and color-coded animated little-guy banners. -->

<p align="center">
  <img src="docs/assets/hero.svg" alt="peep — (••)/ local safety guard for AI coding" width="760" />
</p>

<h1 align="center">Keep every line you earned.</h1>

<p align="center">
  <em>Creation is slow. Erasure is silent.</em><br />
  <strong>peep</strong> helps you ship faster with AI without fear — watching every save locally in ~1ms so an assistant can never quietly delete working functions, drop <code>// ... existing code ...</code>, or break another file behind your back.
</p>

<p align="center">
  100% local · Zero LLM calls · Works with Freebuff, Claude Code, Cursor, Codex, ChatGPT, Windsurf, Copilot &amp; more
</p>

```bash
pip install zerolemma
peep
```

> **10-second first-time setup:** The first time you run `peep` in a folder, it scans for your open AI (Freebuff, Claude Code, Cursor, Codex, etc.) and asks you to press **Enter** to wire its hooks &amp; rules (`knowledge.md`, `.claude/settings.local.json`, `.cursor/hooks.json`, `AGENTS.md`). Pick **Live Guard** and you're protected.

---

## Build without looking over your shoulder

> *Peace of mind is not the absence of motion — it is knowing the floor will hold.*

<p align="center">
  <img src="docs/assets/relax-coffee.svg" alt="Sit back and relax — he watches every save" width="760" />
</p>

Start **`peep`** (or **`zl`**), pick your project folder (or hit `Enter` for the current one), and choose **Live Guard**. Keep your attention on what you're creating instead of babysitting every diff.

- **Starts in a blink:** ~125ms cold snapshot, ~68ms warm start.
- **Speaks only when needed:** Clean edits pass in complete silence.
- **Nothing is ever lost:** Bad AI edits roll back atomically and save the rejected version to `.zerolemma/quarantine/`.

---

## Stop what hides in plain sight

> *A guard that only complains is noise. A guard that names the flaw teaches the tool to fix itself.*

<p align="center">
  <img src="docs/assets/blocked.svg" alt="Slams the gate shut on silent sabotage" width="760" />
</p>

AI rarely announces what it threw away. **`peep`** catches the five silent shortcuts that break real projects — and tells the AI **exactly** which file, line, and function to restore:

- **Lazy truncation** — catches `// ... existing code ...`, `# rest of implementation`, and placeholder comments.
- **Stealth deletions** — catches silently removed functions, methods, classes, and wiped code blocks.
- **Broken callers** — repo-wide call graph catches deleted or changed signatures that break other files.
- **Fake fixes &amp; fake tests** — catches newly added empty `try/catch`, `except: pass`, deleted assertions, and `@skip`.
- **Broken syntax** — catches missing braces/colons immediately without spamming false errors.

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

Protection that interrupts real engineering gets turned off. **`peep`** understands structure so real progress never gets flagged:

- **Renames &amp; refactors pass `CLEAN`:** AST structural fingerprinting recognizes renamed functions and cross-file moves automatically.
- **250 languages locally:** Tree-sitter + multi-family structural engine covering Python, JS/TS, C/C++, C#, Go, Rust, Luau, Lua, Java, Kotlin, Swift, Zig, Ruby, PHP, GLSL, PowerShell, SQL, and 230+ more (`peep languages`).
- **Auto-detects 40+ AI tools:** On first open (or via `peep connect`), wires hooks + `.zerolemma/BLOCKED.md` feedback straight into Freebuff, Codebuff, Claude Code, Cursor, Codex, ChatGPT, Windsurf, Aider, OpenClaw, Hermes, and Copilot (`peep radar`).

---

## You hold the reins

> *Discipline serves the builder — never the reverse.*

<p align="center">
  <img src="docs/assets/pause.svg" alt="Press P anytime to let him nap" width="760" />
</p>

Doing an intentional teardown or big manual refactor? Control `peep` with a single keystroke:

| Key | Action |
|---|---|
| **`P`** | Pause / Resume watching (re-baselines manual edits in ~68ms) |
| **`A`** | Accept a blocked edit if you actually meant to delete it |
| **`C`** | Copy the exact fix message to paste straight to any AI chat |
| **`D`** | Show full details on the last blocked edit |
| **`Q`** | Stop watching and return to your prompt |

<details>
<summary><strong>All CLI commands, Git hooks &amp; MCP setup</strong></summary>

Every command works with both `peep` and `zl`:

```bash
peep                       # Interactive menu + folder picker
peep watch --auto-revert   # Live guard with atomic rollback + quarantine
peep watch                 # Live monitor (alert only)
peep check                 # Check modified files against Git HEAD
peep connect               # Auto-wire Claude Code, Cursor, AGENTS.md & open AI tools
peep radar                 # Detect running & installed AI coding tools
peep languages [query]     # Browse or search all 250 supported languages
peep mascot [name|all]     # Preview the little guy's animations (try: peep mascot coffee_pop)
peep install-hook          # Install Git pre-commit hook (peep check --staged)
peep graph <symbol>        # Show repo-wide callers & callees of any function
peep undo <file>           # Restore a prior clean snapshot from the undo journal
peep init                  # Generate a customizable zerolemma.toml
peep hook                  # PreToolUse (blocks before disk write) & PostToolUse stdin hook
peep mcp                   # Stdio MCP server exposing verify_code_edit(file_path)
```

</details>

---

<p align="center">
  <em>Trust what you verify.</em> · MIT License · ZeroLemma · <code>\(••)/</code>
</p>
