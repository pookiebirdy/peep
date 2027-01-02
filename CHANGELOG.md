<!-- CHANGELOG.md — Markdown, peep (ZeroLemma). Release history. -->

# Changelog

All notable changes to **peep** (`zerolemma`) are documented here.

## [0.4.0] — 2027-01-01

### Added
- **`peep demo` (`--roblox`)** — 1-second zero-risk sandbox demo showing real sabotage detection, atomic auto-revert, and AI fix message generation without touching your repo.
- **`peep doctor` / `peep status` (`--json`)** — single-screen workspace health check showing watched files, connected AI hooks, config, and honest Roblox Studio / Unity readiness warnings.
- **`peep guard`** — 1-word shortcut to start Live Guard immediately with atomic auto-revert enabled.
- **`peep update` & `[U]` in menu** — checks PyPI, asks a simple `[Y/n]` prompt, and auto-updates in place (`pip`, `pipx`, or `uv tool`).
- **Grouped CLI help panels** (`Quick Start`, `Setup & AI`, `Recovery & Inspection`, `Agent Integrations`) and unified `peep | ZEROLEMMA GATE` branding.
- **Interactive launcher improvements** — auto-uses your current project folder on launch (with `[F] Choose / Change Folder` in the menu), pressing `Enter` launches `[1] Live Guard` directly, plus `[S] Project Health`, `[D] Run 1-Second Demo`, and `[U] Update peep`.
- **Dedicated documentation** — `docs/ROBLOX_STUDIO.md`, `docs/UNITY.md`, `docs/AI_TOOLS.md`, `CHANGELOG.md`, and `CONTRIBUTING.md`.

### Fixed
- **Roblox Studio Luau long strings & leveled comments** — `[[ ... ]]`, `[=[ ... ]=]`, and `--[=[ ... ]=]` are now properly masked so keywords inside multiline strings never trigger false `ZL000` syntax errors.
- **Typed & multi-line Luau function signatures** — balanced-parenthesis extraction now handles nested Luau function types (`cb: (Player, number) -> ()`) and multi-line parameter lists.
- **Luau inline ternary vs `if ... then ... else ... end`** — fixed block balance counting on single-line expressions and statements.
- **Roblox `.rbxlx` UTF-8 BOM handling** — strips leading `\ufeff` before XML parsing so Windows/Studio-saved `.rbxlx` files parse cleanly.
- **Deep Roblox project detection** — discovers `.luau` / `.rbxlx` files across `src/`, `game/`, `scripts/`, `ServerScriptService/`, `ReplicatedStorage/`, and `StarterPlayer/` plus `aftman.toml` / `rokit.toml` / `selene.toml`, and clearly distinguishes Rojo live mode vs `.rbxlx` vs binary `.rbxl`.

## [0.3.2] — 2026-12-29

### Added
- Roblox Studio (`.rbxlx` / `.rbxmx` XML place & model extraction + Luau) and Unity (`Assets/**/*.cs`, `[SerializeField]`, shaders, `Library/` pruning) support.
- 30-test adversarial Roblox/Unity & multi-language gauntlet (`262/262` passing).
- Modern `.cursor/rules/peep.mdc` (`alwaysApply: true`) installer.
- Animated SVG banners and `.gitattributes` LF normalization.
