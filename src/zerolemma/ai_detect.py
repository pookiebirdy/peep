# ai_detect.py — Python 3.11+, ZeroLemma Gate. Live AI tool process radar, installation detector, and integration mapper.

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

ToolKind = Literal["ide", "cli_agent", "desktop_app", "local_llm", "extension"]
ToolStatus = Literal["running", "installed", "configured"]


@dataclass(frozen=True, slots=True)
class AIToolSpec:
    """Signature specification for detecting an AI coding tool, desktop app, CLI agent, or LLM host."""

    id: str
    name: str
    kind: ToolKind
    process_names: tuple[str, ...] = ()
    cmdline_patterns: tuple[str, ...] = ()
    cli_binaries: tuple[str, ...] = ()
    workspace_markers: tuple[str, ...] = ()
    home_markers: tuple[str, ...] = ()
    integration_mode: str = "AGENTS.md + .zerolemma/BLOCKED.md"
    rule_file: str | None = None


@dataclass(frozen=True, slots=True)
class DetectedAITool:
    """Detection outcome for a single AI tool on this machine or workspace."""

    id: str
    name: str
    kind: ToolKind
    running: bool
    installed: bool
    configured_in_repo: bool
    integration_mode: str
    evidence: tuple[str, ...] = ()
    rule_file: str | None = None

    @property
    def status(self) -> ToolStatus:
        if self.running:
            return "running"
        if self.configured_in_repo:
            return "configured"
        return "installed"

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "status": self.status,
            "running": self.running,
            "installed": self.installed,
            "configured_in_repo": self.configured_in_repo,
            "integration_mode": self.integration_mode,
            "evidence": list(self.evidence),
        }


@dataclass(slots=True)
class RadarReport:
    """Aggregate result from scanning open AI programs, installed CLIs, and workspace configs."""

    tools: list[DetectedAITool] = field(default_factory=list)
    running_process_count: int = 0

    @property
    def running_tools(self) -> list[DetectedAITool]:
        return [t for t in self.tools if t.running]

    @property
    def installed_tools(self) -> list[DetectedAITool]:
        return [t for t in self.tools if not t.running]

    def to_dict(self) -> dict[str, object]:
        return {
            "running_count": len(self.running_tools),
            "detected_count": len(self.tools),
            "running": [t.to_dict() for t in self.running_tools],
            "installed_or_configured": [t.to_dict() for t in self.installed_tools],
        }


ProcessSnapshotFunc = Callable[[], tuple[set[str], list[str]]]

AI_TOOL_SPECS: tuple[AIToolSpec, ...] = (
    AIToolSpec(
        id="freebuff",
        name="Freebuff",
        kind="cli_agent",
        process_names=("freebuff.exe", "freebuff"),
        cmdline_patterns=(
            r"(?:^|[\\/\s\"'])freebuff(?:\.exe|\.cmd|\.js)?(?:\s|$|\"|')",
            r"\bfreebuff\b",
        ),
        cli_binaries=("freebuff",),
        workspace_markers=("knowledge.md", ".freebuff", ".codebuff"),
        home_markers=(".freebuff", ".codebuff", ".config/manicode"),
        integration_mode="knowledge.md + AGENTS.md + .zerolemma/BLOCKED.md",
        rule_file="knowledge.md",
    ),
    AIToolSpec(
        id="codebuff",
        name="Codebuff",
        kind="cli_agent",
        process_names=("codebuff.exe", "codebuff"),
        cmdline_patterns=(
            r"(?:^|[\\/\s\"'])codebuff(?:\.exe|\.cmd|\.js)?(?:\s|$|\"|')",
            r"@codebuff/",
        ),
        cli_binaries=("codebuff",),
        workspace_markers=("knowledge.md", ".codebuff"),
        home_markers=(".codebuff", ".config/manicode"),
        integration_mode="knowledge.md + AGENTS.md + .zerolemma/BLOCKED.md",
        rule_file="knowledge.md",
    ),
    AIToolSpec(
        id="claude-code",
        name="Claude Code",
        kind="cli_agent",
        process_names=("claude.exe", "claude"),
        cmdline_patterns=(r"(?:^|[\\/\s\"'])claude(?:\.exe|\.cmd|\.js)?(?:\s|$|\"|')", r"@anthropic-ai/claude-code"),
        cli_binaries=("claude",),
        workspace_markers=(".claude", "CLAUDE.md"),
        home_markers=(".claude",),
        integration_mode="PreToolUse Hook (.claude/settings.local.json) + CLAUDE.md",
        rule_file="CLAUDE.md",
    ),
    AIToolSpec(
        id="claude-desktop",
        name="Claude Desktop",
        kind="desktop_app",
        process_names=("claude.exe", "claude desktop", "claude"),
        cmdline_patterns=(r"AnthropicClaude", r"Claude\.app"),
        home_markers=("AppData/Roaming/Claude", "Library/Application Support/Claude", ".config/Claude"),
        integration_mode="MCP Server (zl mcp) + Clipboard [C]",
    ),
    AIToolSpec(
        id="chatgpt",
        name="ChatGPT Desktop",
        kind="desktop_app",
        process_names=("chatgpt.exe", "chatgpt"),
        cmdline_patterns=(r"ChatGPT\.app", r"OpenAI\.ChatGPT"),
        home_markers=("AppData/Local/Packages/OpenAI.ChatGPT-Desktop", "Library/Application Support/com.openai.chat"),
        integration_mode="Clipboard [C] + .zerolemma/BLOCKED.md",
    ),
    AIToolSpec(
        id="codex",
        name="OpenAI Codex CLI",
        kind="cli_agent",
        process_names=("codex.exe", "codex"),
        cmdline_patterns=(r"(?:^|[\\/\s\"'])codex(?:\.exe|\.cmd|\.js)?(?:\s|$|\"|')", r"@openai/codex"),
        cli_binaries=("codex",),
        workspace_markers=(".codex", "AGENTS.md"),
        home_markers=(".codex",),
        integration_mode="AGENTS.md + .zerolemma/BLOCKED.md + MCP",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="openclaw",
        name="OpenClaw",
        kind="cli_agent",
        process_names=("openclaw.exe", "openclaw", "openclaw-gateway.exe", "openclaw-gateway"),
        cmdline_patterns=(r"\bopenclaw(?:-[a-z]+)?\b",),
        cli_binaries=("openclaw",),
        workspace_markers=(".openclaw", "openclaw.json"),
        home_markers=(".openclaw",),
        integration_mode="AGENTS.md + MCP (zl mcp) + .zerolemma/BLOCKED.md",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="hermes",
        name="Hermes Agent",
        kind="cli_agent",
        process_names=("hermes.exe", "hermes", "hermes-agent.exe", "hermes-agent"),
        cmdline_patterns=(r"\bhermes(?:-agent)?\b",),
        cli_binaries=("hermes", "hermes-agent"),
        workspace_markers=(".hermes", "hermes.yaml", "hermes.toml"),
        home_markers=(".hermes",),
        integration_mode="AGENTS.md + MCP (zl mcp) + .zerolemma/BLOCKED.md",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="cursor",
        name="Cursor",
        kind="ide",
        process_names=("cursor.exe", "cursor"),
        cmdline_patterns=(r"Cursor\.app", r"[\\/]cursor[\\/]"),
        cli_binaries=("cursor",),
        workspace_markers=(".cursor", ".cursorrules"),
        home_markers=(".cursor",),
        integration_mode="afterFileEdit Hook (.cursor/hooks.json) + .cursorrules",
        rule_file=".cursorrules",
    ),
    AIToolSpec(
        id="windsurf",
        name="Windsurf",
        kind="ide",
        process_names=("windsurf.exe", "windsurf"),
        cmdline_patterns=(r"Windsurf\.app", r"[\\/]windsurf[\\/]"),
        cli_binaries=("windsurf",),
        workspace_markers=(".windsurfrules", ".windsurf"),
        home_markers=(".codeium/windsurf",),
        integration_mode=".windsurfrules + MCP (zl mcp)",
        rule_file=".windsurfrules",
    ),
    AIToolSpec(
        id="antigravity",
        name="Antigravity",
        kind="ide",
        process_names=("antigravity.exe", "antigravity"),
        cmdline_patterns=(r"antigravity",),
        cli_binaries=("agy", "antigravity"),
        workspace_markers=(".agents", "GEMINI.md"),
        home_markers=(".gemini/antigravity",),
        integration_mode="AGENTS.md + MCP (zl mcp) + .zerolemma/BLOCKED.md",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="gemini-cli",
        name="Gemini CLI",
        kind="cli_agent",
        process_names=("gemini.exe", "gemini"),
        cmdline_patterns=(r"@google/gemini-cli", r"(?:^|[\\/\s\"'])gemini(?:\.exe|\.cmd|\.js)?(?:\s|$|\"|')"),
        cli_binaries=("gemini",),
        workspace_markers=("GEMINI.md", ".gemini"),
        home_markers=(".gemini",),
        integration_mode="GEMINI.md + MCP (zl mcp)",
        rule_file="GEMINI.md",
    ),
    AIToolSpec(
        id="vscode-copilot",
        name="VS Code / Copilot",
        kind="ide",
        process_names=("code.exe", "code - insiders.exe", "code", "electron"),
        cmdline_patterns=(r"Visual Studio Code", r"vscode", r"copilot"),
        cli_binaries=("code",),
        workspace_markers=(".github/copilot-instructions.md", ".vscode"),
        home_markers=(".vscode",),
        integration_mode=".github/copilot-instructions.md + Live Guard",
        rule_file=".github/copilot-instructions.md",
    ),
    AIToolSpec(
        id="aider",
        name="Aider",
        kind="cli_agent",
        process_names=("aider.exe", "aider"),
        cmdline_patterns=(r"\baider(?:\.exe)?\b",),
        cli_binaries=("aider",),
        workspace_markers=(".aider.conf.yml", ".aiderignore"),
        home_markers=(".aider.conf.yml",),
        integration_mode="AGENTS.md + Git Pre-Commit Hook",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="opencode",
        name="OpenCode",
        kind="cli_agent",
        process_names=("opencode.exe", "opencode"),
        cmdline_patterns=(r"\bopencode\b",),
        cli_binaries=("opencode",),
        workspace_markers=(".opencode", "opencode.json"),
        home_markers=(".config/opencode", ".opencode"),
        integration_mode="AGENTS.md + MCP (zl mcp)",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="goose",
        name="Goose (Block)",
        kind="cli_agent",
        process_names=("goose.exe", "goose"),
        cmdline_patterns=(r"\bgoose\s+(?:session|run|mcp)\b",),
        cli_binaries=("goose",),
        workspace_markers=(".goosehints", ".goose"),
        home_markers=(".config/goose",),
        integration_mode="MCP (zl mcp) + .goosehints",
        rule_file=".goosehints",
    ),
    AIToolSpec(
        id="cline",
        name="Cline",
        kind="extension",
        cmdline_patterns=(r"saoudrizwan\.claude-dev", r"\bcline\b"),
        cli_binaries=("cline",),
        workspace_markers=(".clinerules",),
        home_markers=(".cline",),
        integration_mode=".clinerules + MCP (zl mcp)",
        rule_file=".clinerules",
    ),
    AIToolSpec(
        id="roo-code",
        name="Roo Code",
        kind="extension",
        cmdline_patterns=(r"rooveterinaryinc\.roo-cline", r"\broo-code\b"),
        workspace_markers=(".roorules", ".roo"),
        home_markers=(".roo",),
        integration_mode=".roorules + MCP (zl mcp)",
        rule_file=".roorules",
    ),
    AIToolSpec(
        id="kilo-code",
        name="Kilo Code",
        kind="extension",
        cmdline_patterns=(r"\bkilocode\b",),
        workspace_markers=(".kilocode", ".kilocoderules"),
        integration_mode="AGENTS.md + MCP (zl mcp)",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="continue",
        name="Continue.dev",
        kind="extension",
        cmdline_patterns=(r"continue\.continue",),
        workspace_markers=(".continue", ".continuerules"),
        home_markers=(".continue",),
        integration_mode=".continuerules + MCP (zl mcp)",
        rule_file=".continuerules",
    ),
    AIToolSpec(
        id="zed",
        name="Zed",
        kind="ide",
        process_names=("zed.exe", "zed"),
        cmdline_patterns=(r"Zed\.app",),
        cli_binaries=("zed",),
        workspace_markers=(".zed",),
        home_markers=(".config/zed", "AppData/Roaming/Zed"),
        integration_mode="MCP (zl mcp) + AGENTS.md",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="kiro",
        name="Kiro",
        kind="ide",
        process_names=("kiro.exe", "kiro"),
        cmdline_patterns=(r"Kiro\.app",),
        cli_binaries=("kiro",),
        workspace_markers=(".kiro",),
        home_markers=(".kiro",),
        integration_mode="AGENTS.md + MCP (zl mcp)",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="trae",
        name="Trae",
        kind="ide",
        process_names=("trae.exe", "trae"),
        cmdline_patterns=(r"Trae\.app",),
        workspace_markers=(".trae",),
        home_markers=(".trae",),
        integration_mode="AGENTS.md + .zerolemma/BLOCKED.md",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="void",
        name="Void Editor",
        kind="ide",
        process_names=("void.exe",),
        cmdline_patterns=(r"Void\.app",),
        integration_mode="AGENTS.md + .zerolemma/BLOCKED.md",
    ),
    AIToolSpec(
        id="pearai",
        name="PearAI",
        kind="ide",
        process_names=("pearai.exe", "pearai"),
        cmdline_patterns=(r"PearAI\.app",),
        integration_mode="AGENTS.md + .zerolemma/BLOCKED.md",
    ),
    AIToolSpec(
        id="roblox-studio",
        name="Roblox Studio",
        kind="ide",
        process_names=("robloxstudiobeta.exe", "robloxstudio.exe", "robloxstudio"),
        cmdline_patterns=(r"RobloxStudio",),
        workspace_markers=("default.project.json", "wally.toml"),
        integration_mode="Luau + .rbxlx/.rbxmx Live Guard + AGENTS.md",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="unity",
        name="Unity Editor",
        kind="ide",
        process_names=("unity.exe", "unity hub.exe", "unity"),
        cmdline_patterns=(r"Unity\.app", r"Unity Hub"),
        workspace_markers=("ProjectSettings/ProjectVersion.txt", "Packages/manifest.json"),
        integration_mode="Unity C# ([SerializeField]) + Shaders + Library/ skip",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="amazon-q",
        name="Amazon Q Developer",
        kind="cli_agent",
        process_names=("qterm.exe", "qchat"),
        cmdline_patterns=(r"\bamazon-q\b", r"\bq\s+chat\b"),
        cli_binaries=("q",),
        workspace_markers=(".amazonq",),
        home_markers=(".aws/amazonq",),
        integration_mode="AGENTS.md + MCP (zl mcp)",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="amp",
        name="Sourcegraph Amp / Cody",
        kind="cli_agent",
        process_names=("amp.exe", "amp"),
        cmdline_patterns=(r"@sourcegraph/amp", r"\bcody\b"),
        cli_binaries=("amp", "cody"),
        workspace_markers=(".amp",),
        home_markers=(".config/amp",),
        integration_mode="AGENTS.md + MCP (zl mcp)",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="jetbrains",
        name="JetBrains AI / Junie",
        kind="ide",
        process_names=(
            "pycharm64.exe",
            "idea64.exe",
            "rider64.exe",
            "webstorm64.exe",
            "clion64.exe",
            "goland64.exe",
            "rustrover64.exe",
        ),
        workspace_markers=(".junie",),
        integration_mode="AGENTS.md + Git Pre-Commit Hook",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="openhands",
        name="OpenHands / SWE-Agent",
        kind="cli_agent",
        cmdline_patterns=(r"\bopenhands\b", r"\bswe-agent\b"),
        cli_binaries=("openhands",),
        workspace_markers=(".openhands",),
        integration_mode="AGENTS.md + Git Pre-Commit Hook",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="perplexity",
        name="Perplexity Desktop",
        kind="desktop_app",
        process_names=("perplexity.exe", "perplexity"),
        integration_mode="Clipboard [C] + .zerolemma/BLOCKED.md",
    ),
    AIToolSpec(
        id="warp",
        name="Warp AI Terminal",
        kind="desktop_app",
        process_names=("warp.exe", "warp"),
        cmdline_patterns=(r"Warp\.app",),
        integration_mode="AGENTS.md + Clipboard [C]",
    ),
    AIToolSpec(
        id="lm-studio",
        name="LM Studio",
        kind="local_llm",
        process_names=("lm studio.exe", "lm-studio", "lms.exe"),
        cmdline_patterns=(r"LM Studio",),
        cli_binaries=("lms",),
        home_markers=(".cache/lm-studio", ".lmstudio"),
        integration_mode="Local LLM Host -> Live Guard + Clipboard [C]",
    ),
    AIToolSpec(
        id="ollama",
        name="Ollama",
        kind="local_llm",
        process_names=("ollama.exe", "ollama", "ollama app.exe"),
        cmdline_patterns=(r"\bollama\b",),
        cli_binaries=("ollama",),
        home_markers=(".ollama",),
        integration_mode="Local LLM Host -> Live Guard + Git Hook",
    ),
    AIToolSpec(
        id="jan",
        name="Jan",
        kind="local_llm",
        process_names=("jan.exe",),
        cmdline_patterns=(r"Jan\.app",),
        home_markers=("jan",),
        integration_mode="Local LLM Host -> Clipboard [C]",
    ),
    AIToolSpec(
        id="gpt4all",
        name="GPT4All",
        kind="local_llm",
        process_names=("gpt4all.exe", "gpt4all"),
        integration_mode="Local LLM Host -> Clipboard [C]",
    ),
    AIToolSpec(
        id="tabnine",
        name="Tabnine",
        kind="extension",
        process_names=("tabnine.exe", "tabnine"),
        integration_mode="Live Guard + Git Hook",
    ),
    AIToolSpec(
        id="supermaven",
        name="Supermaven",
        kind="extension",
        process_names=("sm-agent.exe", "sm-agent"),
        integration_mode="Live Guard + Git Hook",
    ),
    AIToolSpec(
        id="augment",
        name="Augment Code",
        kind="extension",
        cmdline_patterns=(r"\baugmentcode\b",),
        workspace_markers=(".augment",),
        integration_mode="AGENTS.md + Live Guard",
        rule_file="AGENTS.md",
    ),
    AIToolSpec(
        id="replit",
        name="Replit",
        kind="ide",
        process_names=("replit.exe",),
        workspace_markers=(".replit",),
        integration_mode="AGENTS.md + Live Guard",
        rule_file="AGENTS.md",
    ),
)

_WINDOWS_HOST_FILTER = (
    "Name='node.exe' OR Name='python.exe' OR Name='python3.exe' OR "
    "Name='bun.exe' OR Name='deno.exe'"
)


def _snapshot_processes_windows() -> tuple[set[str], list[str]]:
    names: set[str] = set()
    cmdlines: list[str] = []
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
            check=False,
            creationflags=no_window,
        )
        if proc.returncode == 0:
            for row in csv.reader(io.StringIO(proc.stdout)):
                if row and row[0].strip():
                    names.add(row[0].strip().lower())
    except (OSError, subprocess.SubprocessError):
        pass

    # Query command lines only for script/CLI runtimes so Node/Python AI agents are caught fast.
    try:
        ps_cmd = (
            f"Get-CimInstance Win32_Process -Filter \"{_WINDOWS_HOST_FILTER}\" "
            "| ForEach-Object { if ($_.CommandLine) { $_.CommandLine } }"
        )
        proc2 = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.5,
            check=False,
            creationflags=no_window,
        )
        if proc2.returncode == 0:
            for line in proc2.stdout.splitlines():
                cleaned = line.strip()
                low = cleaned.lower()
                if cleaned and "zerolemma" not in low and "win32_process" not in low:
                    cmdlines.append(cleaned)
    except (OSError, subprocess.SubprocessError):
        pass

    return names, cmdlines


def _snapshot_processes_posix() -> tuple[set[str], list[str]]:
    names: set[str] = set()
    cmdlines: list[str] = []
    try:
        proc = subprocess.run(
            ["ps", "-eo", "comm=,args="],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                stripped = line.strip()
                if not stripped or "zerolemma" in stripped.lower():
                    continue
                parts = stripped.split(None, 1)
                if parts:
                    comm = Path(parts[0]).name.lower()
                    names.add(comm)
                if len(parts) > 1:
                    cmdlines.append(parts[1])
                else:
                    cmdlines.append(stripped)
    except (OSError, subprocess.SubprocessError):
        pass
    return names, cmdlines


def snapshot_running_processes() -> tuple[set[str], list[str]]:
    """Return `(lowercase_process_names, command_lines)` for currently running local processes."""
    if sys.platform == "win32":
        return _snapshot_processes_windows()
    return _snapshot_processes_posix()


def detect_ai_tools(
    root: Path | None = None,
    *,
    process_snapshot_fn: ProcessSnapshotFunc | None = None,
    which_fn: Callable[[str], str | None] | None = None,
    home_dir: Path | None = None,
    include_home_checks: bool = True,
) -> RadarReport:
    """Detect all currently running, installed, and workspace-configured AI coding tools."""
    workspace = (root or Path.cwd()).resolve()
    home = (home_dir or Path.home()).resolve()
    which = which_fn or shutil.which
    proc_names, cmdlines = (
        process_snapshot_fn() if process_snapshot_fn is not None else snapshot_running_processes()
    )

    # Disambiguate Claude Desktop vs Claude Code when `claude.exe` is open
    detected: list[DetectedAITool] = []
    for spec in AI_TOOL_SPECS:
        evidence: list[str] = []
        running = False
        installed = False
        configured = False

        # 1. Process name match
        for pname in spec.process_names:
            low = pname.lower()
            if low == "electron":
                continue
            if low in proc_names:
                # Special case: on Windows, `claude.exe` is Claude Desktop if AnthropicClaude app dir exists
                if spec.id == "claude-code" and low == "claude.exe":
                    if any(re.search(r"claude-code|@anthropic-ai", c, re.IGNORECASE) for c in cmdlines):
                        running = True
                        evidence.append(f"process:{pname}")
                    continue
                running = True
                evidence.append(f"process:{pname}")
                break

        # 2. Command-line pattern match (catches Node/Python/CLI agents like codex, openclaw, hermes, aider)
        if not running and spec.cmdline_patterns:
            for pat in spec.cmdline_patterns:
                regex = re.compile(pat, re.IGNORECASE)
                if any(regex.search(cmd) for cmd in cmdlines):
                    running = True
                    evidence.append("cmdline")
                    break

        # 3. Installed CLI binary on PATH
        for binary in spec.cli_binaries:
            found_bin = which(binary)
            if found_bin:
                installed = True
                evidence.append(f"cli:{binary}")
                break

        # 4. Workspace markers
        for marker in spec.workspace_markers:
            if (workspace / marker).exists():
                configured = True
                evidence.append(f"repo:{marker}")

        # 5. Home directory installation markers
        if include_home_checks:
            for hmarker in spec.home_markers:
                if (home / hmarker).exists():
                    installed = True
                    evidence.append(f"home:~/{hmarker}")
                    break

        if running or installed or configured:
            detected.append(
                DetectedAITool(
                    id=spec.id,
                    name=spec.name,
                    kind=spec.kind,
                    running=running,
                    installed=installed or running,
                    configured_in_repo=configured,
                    integration_mode=spec.integration_mode,
                    evidence=tuple(evidence),
                    rule_file=spec.rule_file,
                )
            )

    # Sort: RUNNING first, then configured-in-repo, then installed, alphabetical within tier
    detected.sort(key=lambda t: (0 if t.running else (1 if t.configured_in_repo else 2), t.name.lower()))
    return RadarReport(tools=detected, running_process_count=len(proc_names))


def format_open_tools_summary(report: RadarReport, *, max_names: int = 5) -> str:
    """Format a compact 1-line summary of currently running AI tools for the launcher header."""
    open_tools = report.running_tools
    if not open_tools:
        return "No open AI apps detected right now"
    names = [t.name for t in open_tools[:max_names]]
    extra = len(open_tools) - len(names)
    suffix = f" +{extra} more" if extra > 0 else ""
    return ", ".join(names) + suffix


def detected_rule_files(report: RadarReport) -> list[str]:
    """Return unique project rule file paths relevant to detected running/installed AI tools."""
    files: list[str] = []
    seen: set[str] = set()
    for tool in report.tools:
        if tool.rule_file and tool.rule_file not in seen:
            seen.add(tool.rule_file)
            files.append(tool.rule_file)
    return files
