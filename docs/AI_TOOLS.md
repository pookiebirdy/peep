<!-- docs/AI_TOOLS.md — Markdown, peep (ZeroLemma). Connecting Claude Code, Cursor, Freebuff, Codex, MCP, and Git hooks. -->

# AI Tools, Hooks &amp; MCP Guide

**peep** auto-detects **40+ AI coding tools** (`peep radar`) and wires hooks or workspace instructions automatically so your AI sees the exact reason an edit was blocked.

## 1-Command Setup

```bash
# Auto-connect Claude Code, Cursor, and any currently running AI tool
peep connect

# Or connect only specific tools
peep connect --tools claude-code
peep connect --tools cursor
peep connect --tools freebuff
peep connect --tools codex,antigravity
peep connect --tools windsurf,copilot
```

Check what is currently wired:

```bash
peep doctor
```

---

## How Each Tool Connects

| Tool | Integration | Files Written |
|---|---|---|
| **Claude Code** | `PreToolUse` hook blocks bad edits *before* disk write + instructions | `.claude/settings.local.json`, `CLAUDE.md`, `AGENTS.md` |
| **Cursor** | `afterFileEdit` hook + modern `alwaysApply` rule | `.cursor/hooks.json`, `.cursor/rules/peep.mdc`, `.cursorrules`, `AGENTS.md` |
| **Freebuff / Codebuff** | Reads workspace rules + `.zerolemma/BLOCKED.md` | `knowledge.md`, `AGENTS.md` |
| **Codex / Antigravity / OpenClaw / Hermes / Aider** | Workspace rules + live `.zerolemma/BLOCKED.md` notice | `AGENTS.md` |
| **Windsurf / VS Code Copilot** | Native rule files + Live Guard | `.windsurfrules` / `.github/copilot-instructions.md` |
| **Any Desktop Chat / Local LLM** | Press `[C]` in Live Guard to copy the exact fix prompt to clipboard | `.zerolemma/BLOCKED.md` |

---

## MCP Server (`peep mcp`)

Add peep as a local stdio MCP server in Claude Desktop, Cursor, Windsurf, Zed, Antigravity, or any MCP client:

```json
{
  "mcpServers": {
    "zerolemma": {
      "command": "peep",
      "args": ["mcp"]
    }
  }
}
```

Exposes the `verify_code_edit(file_path)` tool returning structured violations, blast-radius callers, and override hints.

---

## Git Pre-Commit Hook

Block silent regressions before they ever land in Git history:

```bash
peep install-hook
```

Runs `zl check --staged` on every `git commit`.
