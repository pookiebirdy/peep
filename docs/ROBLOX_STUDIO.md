<!-- docs/ROBLOX_STUDIO.md — Markdown, peep (ZeroLemma). Honest, step-by-step Roblox Studio setup guide. -->

# Roblox Studio Guide

**peep** supports Roblox Luau scripts (`.luau`, `.lua`) and Roblox Studio XML place/model files (`.rbxlx`, `.rbxmx`).

## Which Roblox Workflow Works Live?

| Workflow | Live Auto-Revert? | Studio Updates Automatically? | Notes |
|---|---|---|---|
| **Rojo / Argon** (`.luau` files on disk) | **Yes (~1ms)** | **Yes** | **Recommended.** When an AI breaks a `.luau` file, peep reverts it atomically and Rojo/Argon syncs the clean script right back into Roblox Studio. |
| **XML Place / Model** (`.rbxlx` / `.rbxmx`) | **Yes (on disk)** | **Reopen to reload** | peep extracts every embedded `Script`, `LocalScript`, and `ModuleScript` from the XML and guards each one with Luau rules. Studio does not hot-reload an already-open `.rbxlx` from disk, so reopen the file after an external revert. |
| **Binary `.rbxl` / Cloud-only Place** | **No** | **No** | Binary `.rbxl` files and in-memory Roblox Studio Assistant edits cannot be diffed by a local file watcher. Sync scripts to disk with **Rojo/Argon** or save as **`.rbxlx`**. |

---

## 30-Second Setup (Rojo / Argon — Recommended)

1. Open a terminal inside your Rojo/Argon project folder (where `default.project.json` lives).
2. Connect Roblox ignores (`Packages/`, `DevPackages/`, `ServerPackages/`, `*.rbxl.lock`) and AI rules:

```bash
peep connect --tools roblox
```

3. Verify your setup:

```bash
peep doctor
```

4. Start Live Guard:

```bash
peep guard
```

Now let Claude Code, Cursor, Codex, Freebuff, or any local AI edit your `.luau` files. If it deletes a function, injects `-- ... existing code ...`, or swallows an error with `local _ = pcall(...)`, peep reverts the file in ~1ms and Rojo syncs the clean code back into Studio.

---

## Using `.rbxlx` / `.rbxmx` Without Rojo

1. In Roblox Studio, click **File → Save to File As…** and choose **Roblox XML Place File (`.rbxlx`)**.
2. Run `peep connect --tools roblox` and `peep guard` in that folder.
3. Non-script Studio edits (camera movement, parts, lighting, `UniqueId`) pass **CLEAN** automatically — peep only diffs embedded `Script`, `LocalScript`, and `ModuleScript` sources.
4. Moving a script between services (e.g. `ServerScriptService` → `ReplicatedStorage`) is recognized by structural fingerprinting and passes **CLEAN**.

---

## Try It Safely First

Run a 1-second Roblox Luau simulation in an isolated temp folder:

```bash
peep demo --roblox
```

---

## What peep Catches in Luau

- Lazy placeholders (`-- ... existing code ...`, `--[[ ... ]]`, `-- rest of implementation`)
- Silently deleted functions, module methods, or embedded Studio scripts (`ZL002`)
- Swallowed errors (`local _ = pcall(...)`, empty `if not ok then end`, empty `xpcall` error handler) (`ZL003`)
- Stripped safety checks (`if not player then return end`, `assert(...)`) (`ZL004`)
- Corrupted `.rbxlx` XML tags or unclosed Luau `function`/`if`/`end` blocks (`ZL000`)
- Supports typed Luau signatures (`callback: (Player, number) -> ()`), multi-line headers, `if cond then a else b` expressions, and leveled long strings/comments (`[[ ... ]]`, `[=[ ... ]=]`, `--[=[ ... ]=]`) with zero false positives.
