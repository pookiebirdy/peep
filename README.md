<!-- README.md — Markdown, peep (ZeroLemma). Clean GitHub repository page with animated little-guy section banners. -->

<p align="center">
  <img src="docs/assets/hero.svg" alt="peep — (••)/ local safety guard for AI coding" width="720" />
</p>

<p align="center">
  <strong>Stop AI coding tools from quietly deleting functions, dropping <code>// ... existing code ...</code>, or breaking other files.</strong><br />
  100% local · Zero LLM calls · ~1ms per edit · Works with Claude Code, Cursor, Codex, ChatGPT, Windsurf, Copilot &amp; more.
</p>

```bash
pip install -e .
peep
```

---

<p align="center">
  <img src="docs/assets/relax-coffee.svg" alt="Sit back and relax — he watches every save" width="720" />
</p>

Run **`peep`** (or **`zl`**), pick your project folder (or hit `Enter` for the current one), and choose **Live Guard**. That's it — go back to building while he quietly peeks at every save in the background.

- **Instant startup:** ~125ms cold snapshot, ~68ms warm start.
- **Zero noise:** Normal edits stay silent so your terminal never gets spammed.
- **Zero data loss:** If an AI sabotages a file, he restores your clean copy atomically and saves the rejected edit to `.zerolemma/quarantine/`.

---

<p align="center">
  <img src="docs/assets/blocked.svg" alt="Slams the gate shut on silent sabotage" width="720" />
</p>

When an AI tries to cut corners, the gate slams shut and tells the AI **exactly** what to restore:

- **Lazy truncation** — catches `// ... existing code ...`, `# rest of implementation`, and placeholder comments.
- **Stealth deletions** — catches deleted functions, methods, classes, and silently wiped code blocks.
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

<p align="center">
  <img src="docs/assets/typing.svg" alt="Code freely across 250 languages" width="720" />
</p>

Built so it **never fights normal coding**:

- **Renames &amp; refactors pass `CLEAN`:** AST structural fingerprinting detects function renames and cross-file moves automatically.
- **250 languages locally:** Tree-sitter + multi-family structural engine covering Python, JS/TS, C/C++, C#, Go, Rust, Luau, Lua, Java, Kotlin, Swift, Zig, Ruby, PHP, GLSL, PowerShell, SQL, and 230+ more (`peep languages`).
- **Auto-detects 38+ AI tools:** Run `peep connect` once to wire hooks + `.zerolemma/BLOCKED.md` feedback directly into Claude Code, Cursor, Codex, ChatGPT, Windsurf, Aider, OpenClaw, Hermes, and Copilot (`peep radar`).

---

<p align="center">
  <img src="docs/assets/pause.svg" alt="Press P anytime to let him nap" width="720" />
</p>

You stay in full control with single-key live shortcuts while watching:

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
  MIT License · ZeroLemma · <code>\(••)/</code>
</p>
