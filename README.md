<!-- README.md — Markdown, peep (ZeroLemma). Flagship repository README with animated SVG banners, quick start, honest Roblox/Unity matrix, and full reference. -->

<p align="center">
  <img src="docs/assets/hero.svg" alt="peep — 1ms local safety guard for AI coding" width="760" />
</p>

<p align="center">
  <a href="https://github.com/pookiebirdy/peep/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/pookiebirdy/peep/ci.yml?branch=main&style=flat-square&label=CI&color=22c55e" alt="CI status" /></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-18181b?style=flat-square&labelColor=09090b" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/languages-250-18181b?style=flat-square&labelColor=09090b" alt="250 languages" />
  <img src="https://img.shields.io/badge/tests-273%2F273%20passed-22c55e?style=flat-square&labelColor=09090b" alt="273/273 tests passed" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-18181b?style=flat-square&labelColor=09090b" alt="MIT License" /></a>
</p>

<h1 align="center">Stop AI from quietly breaking your working code.</h1>

<p align="center">
  <em>Creation is slow. Erasure is silent.</em>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> ·
  <a href="#what-peep-catches">What It Catches</a> ·
  <a href="#roblox-studio--unity">Roblox Studio &amp; Unity</a> ·
  <a href="#proven-not-to-ruin-your-code">Proof</a> ·
  <a href="#commands--controls">Commands</a> ·
  <a href="#documentation">Docs</a>
</p>

> *"Nothing moves faster than an AI saying 'Done!' right after replacing 80 lines with `// ... existing code ...`."* — **ZeroLemma**

**peep** is a deterministic, 100% local code guard (`~1ms` per save, zero LLM, zero cloud). When Claude Code, Cursor, Codex, Freebuff, or any AI agent quietly deletes a working function, drops a placeholder comment, or breaks a caller in another file, **peep** restores your clean copy atomically, saves the rejected diff in `.zerolemma/quarantine/`, and hands the AI the exact line and symbol to put back.

---

## Quick Start

```bash
pip install zerolemma
peep demo          # watch a real 1ms block + auto-revert in a safe temp sandbox
peep               # open your project, press Enter to connect & start Live Guard
```

Prefer direct commands with zero menus?

```bash
peep connect       # wire Claude Code, Cursor, Freebuff, AGENTS.md, Roblox, or Unity
peep doctor        # verify hooks, watched files, and engine readiness
peep guard         # start Live Guard with atomic auto-revert immediately
```

---

## How It Works

```text
  AI saves file ──▶ Tree-sitter + SQLite Call Graph (~1.1ms, local)
                          │
            ┌─────────────┴─────────────┐
            ▼                           ▼
         [CLEAN]                    [BLOCKED]
     silent save,              1. atomic revert to clean copy
     snapshot updated          2. rejected copy -> .zerolemma/quarantine/
                               3. exact fix msg -> .zerolemma/BLOCKED.md
```

<p align="center">
  <img src="docs/assets/relax-coffee.svg" alt="peep sitting back in a chair drinking coffee" width="760" />
</p>

Starts in **~125ms** cold (**68ms** warm). Clean saves stay completely quiet so your terminal never floods with noise.

---

## What peep Catches

<p align="center">
  <img src="docs/assets/blocked.svg" alt="peep slamming the red gate on silent sabotage" width="760" />
</p>

- **Lazy truncation** (`// ... existing code ...`, `# rest of implementation`, `--[[ ... ]]`)
- **Silently deleted code** (functions, methods, classes, or sibling `if`/`try` blocks dropped during an unrelated edit)
- **Broken cross-file callers** (deleted or signature-broken symbols still called elsewhere in your repo's SQLite call graph)
- **Hidden regressions** (newly added `except: pass`, empty `catch {}`, `contextlib.suppress`, gutted stubs, removed `@login_required` / `[SerializeField]`, deleted test assertions or added `@skip`)
- **Broken syntax first** (`ZL000` short-circuits parser errors so a missing bracket never triggers fake "deleted function" spam)

```text
(--)|  peep  |  billing.py  |  1.1ms
[BLOCKED] 2 violation(s)  (reverted automatically)

  ERROR  ZL001  line 14   Lazy truncation placeholder ('// ... existing code ...')
  ERROR  ZL002  line 42   Deleted function 'charge_invoice' (still called by checkout.py:84)

  [A] Accept (intentional)  |  [C] Copy AI fix msg  |  [D] Details  |  [P] Pause
```

<details>
<summary><strong>All 11 deterministic rules (ZL000–ZL010)</strong></summary>

| Rule | What it catches | Default |
|---|---|---|
| `ZL000` | New syntax errors (runs first to prevent false cascades) | `error` |
| `ZL001` | Lazy truncation comments (`// ... existing code ...`, `# unchanged`, `-- ...`) | `error` |
| `ZL002` | Silently deleted functions, methods, or classes | `error` |
| `ZL003` | Newly added empty `try/except`, `except: pass`, empty `catch {}`, discarded `pcall` | `error` |
| `ZL004` | Removed `assert`s, null checks, or early-return guards | `warn` |
| `ZL005` | Sudden mass deletion (`>30%` line drop on files with `25+` lines) | `error` |
| `ZL006` | Real function gutted into a stub or hardcoded mock return | `error` |
| `ZL007` | Test sabotage (deleted assertions, `assert True`, early returns, added skips) | `error` |
| `ZL008` | Removed decorators or attributes (`@login_required`, `[Authorize]`, `[SerializeField]`) | `warn` |
| `ZL009` | Broken cross-file call graph (deleted or signature-broken live caller) | `error` |
| `ZL010` | Unrelated sibling block (`if`/`try`/`finally`) wiped out inside a function | `warn` |

</details>

---

## Roblox Studio &amp; Unity

<p align="center">
  <img src="docs/assets/typing.svg" alt="peep typing happily at his desk" width="760" />
</p>

peep speaks **250 languages** locally (Tree-sitter + multi-family structural engine) and auto-detects **40+ AI tools** (`peep radar`). It also has first-class workflows for **Roblox Studio** and **Unity** — with honest clarity on what works live:

| Workflow | Status | How it works |
|---|---|---|
| **Roblox Studio + Rojo / Argon** (`.luau` on disk) | **Live auto-revert** | Every `.luau` save is guarded in ~1ms; auto-reverts sync straight back into Studio. Run `peep connect --tools roblox`. |
| **Roblox Studio `.rbxlx` / `.rbxmx`** (XML places/models) | **Guarded on disk** | Extracts every embedded `Script`, `LocalScript`, and `ModuleScript` and guards them with Luau rules. *(Reopen in Studio after a disk revert.)* |
| **Roblox Studio binary `.rbxl` / Cloud-only** | **Use Rojo or `.rbxlx`** | Local file guards cannot read binary `.rbxl` or in-memory Studio edits. Run `peep doctor` for exact conversion steps. |
| **Unity** (`Assets/**/*.cs` + `.shader` / `.compute`) | **Live auto-revert** | Guards C# scripts, `[SerializeField]` attributes, and shaders while auto-skipping `Library/`, `Temp/`, `Logs/`, and `*.meta`. Run `peep connect --tools unity`. |

Try the Roblox demo without touching any project files:

```bash
peep demo --roblox
```

Full setup guides: **[Roblox Studio Guide](docs/ROBLOX_STUDIO.md)** · **[Unity Guide](docs/UNITY.md)** · **[AI Tools & Hooks Guide](docs/AI_TOOLS.md)**

---

## Proven Not to Ruin Your Code

<p align="center">
  <img src="docs/assets/proof.svg" alt="peep holding up test results: 273/273 passing, 0 false positives" width="760" />
</p>

Structural AST fingerprinting tells the difference between renaming or moving a function across files versus quietly deleting it.

| Verification Suite | Result |
|---|---|
| Full test suite (`pytest`) | **273 / 273 passed** (including 1,000-LOC torture + Roblox/Unity adversarial gauntlet) |
| Real coding edits (renames, moves, bug fixes) | **50 / 50 CLEAN — 0 false positives** |
| Adversarial red-team evasions | **30 / 30 BLOCKED** |
| Revert safety | Atomic temp-file swap; every rejected edit is preserved in `.zerolemma/quarantine/` |

---

## Commands &amp; Controls

<p align="center">
  <img src="docs/assets/pause.svg" alt="peep napping when paused with P" width="760" />
</p>

### Live Guard Keyboard Controls

| Key | Action |
|---|---|
| `P` | Pause or resume watching (re-baselines manual edits in ~68ms) |
| `A` | Accept a blocked edit when the deletion was intentional |
| `C` | Copy the exact AI fix message to your clipboard |
| `D` | Expand full violation details for the last blocked edit |
| `L` | Clear terminal and redraw status bar |
| `Q` | Stop watching |

### CLI Reference

Every command works with both `peep` and `zl`:

| Group | Command | What it does |
|---|---|---|
| **Quick Start** | `peep` | Interactive menu + 10-second AI/engine setup (`Enter` starts Live Guard) |
| | `peep demo [--roblox]` | Run a 1-second live sabotage + auto-revert sandbox demo |
| | `peep doctor` / `peep status` | Check hooks, config, watched files, and Roblox/Unity readiness |
| | `peep guard [path]` | Start Live Guard immediately with atomic auto-revert |
| | `peep update` | Check PyPI and auto-update after a simple `[Y/n]` confirm |
| | `peep watch [path]` | Alert-only live monitor (add `--auto-revert` to revert) |
| | `peep check [file]` | One-shot check of modified files against Git HEAD or snapshots |
| **Setup &amp; AI** | `peep connect [--tools ...]` | Wire Claude Code, Cursor, Freebuff, Codex, Roblox, or Unity |
| | `peep radar` | Detect currently running and installed AI coding tools |
| | `peep init` | Create a customizable `zerolemma.toml` |
| | `peep install-hook` | Install a Git `pre-commit` hook (`peep check --staged`) |
| **Recovery &amp; Info** | `peep accept <file>` | Approve an intentional edit as the new baseline |
| | `peep undo <file>` | Restore an earlier snapshot from `.zerolemma/journal/` |
| | `peep graph <symbol>` | Inspect repo-wide callers, callees, and blast radius |
| | `peep languages [query]` | Search all 250 supported languages |
| | `peep mascot [name\|all]` | Preview terminal mascot animations |
| **Integrations** | `peep hook` | `PreToolUse` / `PostToolUse` stdio firewall hook |
| | `peep mcp` | Local stdio MCP server (`verify_code_edit`) |

---

## Documentation

- **[Roblox Studio Setup &amp; FAQ](docs/ROBLOX_STUDIO.md)** — Rojo/Argon live sync, `.rbxlx`/`.rbxmx` XML guarding, binary `.rbxl` notes, and Luau rules
- **[Unity Setup](docs/UNITY.md)** — C# `[SerializeField]`, shaders, and `Library/` exclusion
- **[AI Tools, Hooks &amp; MCP](docs/AI_TOOLS.md)** — Claude Code, Cursor, Freebuff, Codex, Antigravity, Windsurf, Copilot, and MCP JSON configs
- **[Changelog](CHANGELOG.md)** — release history
- **[Contributing &amp; Red-Team Evasions](CONTRIBUTING.md)** — how to run tests or submit a new bypass test case

---

<p align="center">
  <em>Trust what you verify.</em> · <a href="LICENSE">MIT License</a> · ZeroLemma · <code>\(••)/</code>
</p>
