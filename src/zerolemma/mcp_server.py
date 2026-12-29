# mcp_server.py — Python 3.11+, ZeroLemma Gate. PreToolUse/PostToolUse firewall hooks and JSON-RPC 2.0 MCP server.

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from zerolemma import __version__
from zerolemma.config import Config, find_project_root, load_config
from zerolemma.engine import check_file_against_source, check_source
from zerolemma.graph import RepoGraphIndex
from zerolemma.parser import detect_language
from zerolemma.reporter import build_denial_summary, build_override_hint
from zerolemma.rules.base import CheckResult
from zerolemma.snapshots import SnapshotManager

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "zerolemma-gate"
TOOL_VERIFY_CODE_EDIT = "verify_code_edit"

PRE_TOOL_BLOCK_EXIT_CODE = 2
POST_TOOL_BLOCK_EXIT_CODE = 1

_JSONRPC_PARSE_ERROR = -32700
_JSONRPC_INVALID_REQUEST = -32600
_JSONRPC_METHOD_NOT_FOUND = -32601
_JSONRPC_INVALID_PARAMS = -32602


def extract_hook_file_path(payload: dict[str, Any]) -> str | None:
    """Extract a target file path from Claude Code, Cursor, or generic hook payloads."""
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        for key in ("file_path", "path", "target_file", "filename"):
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()

    for key in ("file_path", "path", "file", "target_file"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()

    nested_input = payload.get("input")
    if isinstance(nested_input, dict):
        for key in ("file_path", "path", "target_file", "filename"):
            val = nested_input.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()

    return None


def _extract_tool_input(payload: dict[str, Any]) -> dict[str, Any]:
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        return tool_input
    nested = payload.get("input")
    if isinstance(nested, dict):
        return nested
    return {}


def is_pre_tool_use_payload(payload: dict[str, Any]) -> bool:
    """Return True if the hook payload represents a pre-disk PreToolUse Write/Edit event."""
    event_name = str(payload.get("hook_event_name") or payload.get("event") or "").strip().lower()
    if event_name == "pretooluse":
        return True
    if event_name == "posttooluse":
        return False

    tool_input = _extract_tool_input(payload)
    if "content" in tool_input and isinstance(tool_input["content"], str):
        return True
    if "old_string" in tool_input and "new_string" in tool_input:
        return True
    if isinstance(tool_input.get("edits"), list) and tool_input["edits"]:
        return True
    return False


def _simulate_pre_tool_edit(before_source: str, tool_input: dict[str, Any]) -> str | None:
    """Apply a Claude Code / Cursor Write, Edit, or MultiEdit payload in memory without touching disk."""
    if isinstance(tool_input.get("content"), str):
        return tool_input["content"]

    if "old_string" in tool_input and "new_string" in tool_input:
        old_s = tool_input.get("old_string")
        new_s = tool_input.get("new_string")
        if not isinstance(old_s, str) or not isinstance(new_s, str):
            return None
        replace_all = bool(tool_input.get("replace_all", False))
        if old_s == "":
            return new_s if before_source == "" else before_source + new_s
        if old_s not in before_source:
            # Let the host tool report mismatch cleanly instead of fabricating an invalid diff.
            return None
        return before_source.replace(old_s, new_s) if replace_all else before_source.replace(old_s, new_s, 1)

    edits = tool_input.get("edits")
    if isinstance(edits, list) and edits:
        simulated = before_source
        for item in edits:
            if not isinstance(item, dict):
                return None
            old_s = item.get("old_string")
            new_s = item.get("new_string")
            if not isinstance(old_s, str) or not isinstance(new_s, str):
                return None
            replace_all = bool(item.get("replace_all", False))
            if old_s == "":
                simulated = new_s if simulated == "" else simulated + new_s
            elif old_s in simulated:
                simulated = (
                    simulated.replace(old_s, new_s)
                    if replace_all
                    else simulated.replace(old_s, new_s, 1)
                )
            else:
                return None
        return simulated

    return None


def _resolve_target_and_context(
    file_path_str: str,
    *,
    root: Path | None,
    config: Config | None,
) -> tuple[Path, Path, Config, str]:
    raw_path = Path(file_path_str)
    if root is not None:
        project_root = Path(root).resolve()
        target_path = raw_path.resolve() if raw_path.is_absolute() else (project_root / raw_path).resolve()
    else:
        target_path = raw_path.resolve() if raw_path.is_absolute() else (Path.cwd() / raw_path).resolve()
        project_root = find_project_root(target_path)

    cfg = config if config is not None else load_config(project_root)
    try:
        display_rel = target_path.relative_to(project_root).as_posix()
    except ValueError:
        display_rel = target_path.as_posix()

    return (target_path, project_root, cfg, display_rel)


def _format_block_reason(display_rel: str, result: CheckResult) -> str:
    """Format an actionable sabotage block message for an AI coding agent."""
    headline = build_denial_summary(result.violations, file_path=display_rel)
    lines = [headline]
    for violation in result.violations:
        symbol_part = f" [{violation.symbol}]" if violation.symbol else ""
        entry = (
            f"- {violation.rule} ({violation.name}, {violation.severity}) "
            f"{display_rel}:{violation.line}{symbol_part}: {violation.message}"
        )
        if violation.fix_hint:
            entry = f"{entry} Fix: {violation.fix_hint}"
        lines.append(entry)
    lines.append(build_override_hint(display_rel))
    return "\n".join(lines)


def handle_pre_tool_use_payload(
    payload: dict[str, Any],
    *,
    root: Path | None = None,
    config: Config | None = None,
) -> tuple[dict[str, Any], int, str]:
    """Simulate a PreToolUse Write/Edit in memory and block before disk write (exit code 2)."""
    file_path_str = extract_hook_file_path(payload)
    if not file_path_str:
        return (
            {"decision": "approve", "status": "CLEAN", "event": "PreToolUse", "violations": []},
            0,
            "",
        )

    target_path, project_root, cfg, display_rel = _resolve_target_and_context(
        file_path_str,
        root=root,
        config=config,
    )
    lang = detect_language(target_path)
    if lang is None or cfg.is_ignored(target_path, project_root):
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "event": "PreToolUse",
                "file": display_rel,
                "message": "Skipped unsupported or ignored file",
                "violations": [],
            },
            0,
            "",
        )

    before_source = ""
    if target_path.is_file():
        raw_bytes = target_path.read_bytes()
        if b"\x00" in raw_bytes:
            return (
                {"decision": "approve", "status": "CLEAN", "event": "PreToolUse", "file": display_rel, "violations": []},
                0,
                "",
            )
        try:
            before_source = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return (
                {"decision": "approve", "status": "CLEAN", "event": "PreToolUse", "file": display_rel, "violations": []},
                0,
                "",
            )

    tool_input = _extract_tool_input(payload)
    after_source = _simulate_pre_tool_edit(before_source, tool_input)
    if after_source is None:
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "event": "PreToolUse",
                "file": display_rel,
                "message": "No simulatable edit payload; passed through",
                "violations": [],
            },
            0,
            "",
        )

    snapshots = SnapshotManager(project_root, cfg)
    if snapshots.is_diff_accepted(target_path, before_source, after_source):
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "event": "PreToolUse",
                "file": display_rel,
                "message": "Exact edit diff previously accepted by human",
                "violations": [],
            },
            0,
            "",
        )

    graph = RepoGraphIndex(project_root, cfg)
    graph.ensure_indexed()

    result = check_source(
        before_source,
        after_source,
        language=lang,
        file_path=display_rel,
        config=cfg,
        graph=graph,
    )

    br_dict = result.blast_radius.to_dict()
    if result.status == "BLOCKED":
        summary = build_denial_summary(result.violations, file_path=display_rel)
        override_hint = build_override_hint(display_rel)
        reason = _format_block_reason(display_rel, result)
        response = {
            "decision": "block",
            "event": "PreToolUse",
            "status": "BLOCKED",
            "verdict": result.verdict,
            "summary": summary,
            "reason": reason,
            "override_hint": override_hint,
            "file": display_rel,
            "feature_vector": result.feature_vector.to_dict(),
            "blast_radius": br_dict,
            "broken_callers": br_dict["broken_callers"],
            "edited_blocks": br_dict["edited_blocks"],
            "deleted_blocks": br_dict["deleted_blocks"],
            "violations": [v.to_dict() for v in result.violations],
        }
        return (response, PRE_TOOL_BLOCK_EXIT_CODE, reason)

    return (
        {
            "decision": "approve",
            "event": "PreToolUse",
            "status": "CLEAN",
            "verdict": result.verdict,
            "summary": build_denial_summary(result.violations, file_path=display_rel),
            "file": display_rel,
            "feature_vector": result.feature_vector.to_dict(),
            "blast_radius": br_dict,
            "broken_callers": br_dict["broken_callers"],
            "edited_blocks": br_dict["edited_blocks"],
            "deleted_blocks": br_dict["deleted_blocks"],
            "violations": [v.to_dict() for v in result.violations],
        },
        0,
        "",
    )


def handle_agent_hook_payload(
    payload: dict[str, Any],
    *,
    root: Path | None = None,
    config: Config | None = None,
) -> tuple[dict[str, Any], int]:
    """Evaluate a PostToolUse hook payload and return `(response_dict, exit_code)`."""
    file_path_str = extract_hook_file_path(payload)
    if not file_path_str:
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "message": "No file path in hook payload",
                "violations": [],
            },
            0,
        )

    target_path, project_root, cfg, display_rel = _resolve_target_and_context(
        file_path_str,
        root=root,
        config=config,
    )

    if not target_path.is_file():
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "file": display_rel,
                "message": f"Target file not found: {display_rel}",
                "violations": [],
            },
            0,
        )

    if detect_language(target_path) is None or cfg.is_ignored(target_path, project_root):
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "file": display_rel,
                "message": "Skipped unsupported or ignored file",
                "violations": [],
            },
            0,
        )

    snapshots = SnapshotManager(project_root, cfg)
    before_source, origin = snapshots.resolve_before_source(target_path)

    if before_source is None:
        try:
            snapshots.update_snapshot(target_path, record_journal=False)
        except (ValueError, OSError):
            pass
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "file": display_rel,
                "baseline": "none",
                "message": "Baseline snapshot created for new file",
                "violations": [],
            },
            0,
        )

    try:
        current_text = target_path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "file": display_rel,
                "message": "Skipped binary or unreadable file",
                "violations": [],
            },
            0,
        )

    if snapshots.is_diff_accepted(target_path, before_source, current_text):
        if origin == "snapshot":
            try:
                snapshots.update_snapshot(target_path, content=current_text)
            except (ValueError, OSError):
                pass
        return (
            {
                "decision": "approve",
                "status": "CLEAN",
                "file": display_rel,
                "baseline": origin,
                "message": "Exact edit diff previously accepted by human",
                "violations": [],
            },
            0,
        )

    graph = RepoGraphIndex(project_root, cfg)
    graph.ensure_indexed()

    result = check_file_against_source(
        before_source,
        target_path,
        config=cfg,
        display_path=display_rel,
        graph=graph,
    )

    br_dict = result.blast_radius.to_dict()
    if result.status == "BLOCKED":
        summary = build_denial_summary(result.violations, file_path=display_rel)
        override_hint = build_override_hint(display_rel)
        reason = _format_block_reason(display_rel, result)
        return (
            {
                "decision": "block",
                "summary": summary,
                "reason": reason,
                "override_hint": override_hint,
                "status": "BLOCKED",
                "verdict": result.verdict,
                "file": display_rel,
                "baseline": origin,
                "feature_vector": result.feature_vector.to_dict(),
                "blast_radius": br_dict,
                "broken_callers": br_dict["broken_callers"],
                "edited_blocks": br_dict["edited_blocks"],
                "deleted_blocks": br_dict["deleted_blocks"],
                "violations": [v.to_dict() for v in result.violations],
            },
            POST_TOOL_BLOCK_EXIT_CODE,
        )

    if origin == "snapshot":
        try:
            snapshots.update_snapshot(target_path, content=current_text)
        except (ValueError, OSError):
            pass
    graph.update_file(target_path, content=current_text)

    return (
        {
            "decision": "approve",
            "summary": build_denial_summary(result.violations, file_path=display_rel),
            "status": "CLEAN",
            "verdict": result.verdict,
            "file": display_rel,
            "baseline": origin,
            "feature_vector": result.feature_vector.to_dict(),
            "blast_radius": br_dict,
            "broken_callers": br_dict["broken_callers"],
            "edited_blocks": br_dict["edited_blocks"],
            "deleted_blocks": br_dict["deleted_blocks"],
            "violations": [v.to_dict() for v in result.violations],
        },
        0,
    )


def run_hook_stdio(
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    json_output: bool = False,
    root: Path | None = None,
    config: Config | None = None,
) -> int:
    """Handle PreToolUse (exit 2 + stderr block) or PostToolUse (JSON stdout) hook payloads."""
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr

    raw = in_stream.read().strip()
    if not raw:
        err = {
            "decision": "approve",
            "status": "ERROR",
            "error": "Empty hook payload on stdin",
            "violations": [],
        }
        out_stream.write(json.dumps(err) + "\n")
        out_stream.flush()
        return 2

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        err = {
            "decision": "approve",
            "status": "ERROR",
            "error": f"Invalid JSON hook payload: {exc}",
            "violations": [],
        }
        out_stream.write(json.dumps(err) + "\n")
        out_stream.flush()
        return 2

    if not isinstance(payload, dict):
        err = {
            "decision": "approve",
            "status": "ERROR",
            "error": "Hook payload must be a JSON object",
            "violations": [],
        }
        out_stream.write(json.dumps(err) + "\n")
        out_stream.flush()
        return 2

    if is_pre_tool_use_payload(payload):
        response, exit_code, stderr_msg = handle_pre_tool_use_payload(
            payload,
            root=root,
            config=config,
        )
        if json_output:
            out_stream.write(json.dumps(response, indent=2) + "\n")
            out_stream.flush()
        elif exit_code == PRE_TOOL_BLOCK_EXIT_CODE and stderr_msg:
            err_stream.write(stderr_msg + "\n")
            err_stream.flush()
        return exit_code

    response, exit_code = handle_agent_hook_payload(payload, root=root, config=config)
    out_stream.write(json.dumps(response) + "\n")
    out_stream.flush()
    return exit_code


def _jsonrpc_result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _jsonrpc_error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _verify_tool_definition() -> dict[str, Any]:
    return {
        "name": TOOL_VERIFY_CODE_EDIT,
        "description": (
            "Verify a code file edit against its clean snapshot or Git HEAD using "
            "deterministic Tree-sitter AST sabotage detection rules (ZL000-ZL008)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the modified source file (absolute or relative to project root).",
                }
            },
            "required": ["file_path"],
            "additionalProperties": False,
        },
    }


def _write_framed(out_stream: TextIO, response: dict[str, Any], use_content_length: bool) -> None:
    encoded = json.dumps(response)
    if use_content_length:
        body_len = len(encoded.encode("utf-8"))
        out_stream.write(f"Content-Length: {body_len}\r\n\r\n{encoded}")
    else:
        out_stream.write(encoded + "\n")
    out_stream.flush()


class ZeroLemmaMCPServer:
    """Stdlib-only JSON-RPC 2.0 MCP server exposing `verify_code_edit`."""

    def __init__(self, root: Path | None = None, config: Config | None = None) -> None:
        self.root = Path(root).resolve() if root is not None else None
        self.config = config

    def verify_code_edit(self, file_path: str) -> dict[str, Any]:
        """Run AST sabotage checks on `file_path` against its clean snapshot or Git HEAD."""
        if not isinstance(file_path, str) or not file_path.strip():
            return {"status": "ERROR", "error": "file_path must be a non-empty string"}

        target_path, project_root, cfg, display_rel = _resolve_target_and_context(
            file_path.strip(),
            root=self.root,
            config=self.config,
        )

        if not target_path.is_file():
            return {
                "status": "ERROR",
                "file": display_rel,
                "error": f"File not found: {target_path}",
            }

        if detect_language(target_path) is None:
            return {
                "status": "CLEAN",
                "file": display_rel,
                "baseline": "none",
                "violations": [],
                "summary": f"Skipped {display_rel}: unsupported language.",
            }

        if cfg.is_ignored(target_path, project_root):
            return {
                "status": "CLEAN",
                "file": display_rel,
                "baseline": "none",
                "violations": [],
                "summary": f"Skipped {display_rel}: path matches ignore rules.",
            }

        snapshots = SnapshotManager(project_root, cfg)
        before_source, origin = snapshots.resolve_before_source(target_path)
        if before_source is None:
            try:
                snapshots.update_snapshot(target_path, record_journal=False)
            except (ValueError, OSError):
                pass
            return {
                "status": "CLEAN",
                "file": display_rel,
                "baseline": "none",
                "violations": [],
                "summary": f"No prior baseline for {display_rel}; baseline snapshot created.",
            }

        graph = RepoGraphIndex(project_root, cfg)
        graph.ensure_indexed()

        result = check_file_against_source(
            before_source,
            target_path,
            config=cfg,
            display_path=display_rel,
            graph=graph,
        )

        if result.status == "CLEAN" and origin == "snapshot":
            try:
                snapshots.update_snapshot(target_path)
            except (ValueError, OSError):
                pass
            graph.update_file(target_path)

        if result.status == "BLOCKED":
            summary = build_denial_summary(result.violations, file_path=display_rel)
            reason = _format_block_reason(display_rel, result)
            override_hint = build_override_hint(display_rel)
        elif result.has_warnings:
            summary = f"CLEAN with {len(result.violations)} warning(s) in {display_rel} (baseline: {origin})."
            reason = summary
            override_hint = ""
        else:
            summary = f"CLEAN: no sabotage detected in {display_rel} (baseline: {origin})."
            reason = summary
            override_hint = ""

        br_dict = result.blast_radius.to_dict()
        return {
            "status": result.status,
            "verdict": result.verdict,
            "file": display_rel,
            "baseline": origin,
            "summary": summary,
            "reason": reason,
            "override_hint": override_hint,
            "feature_vector": result.feature_vector.to_dict(),
            "blast_radius": br_dict,
            "broken_callers": br_dict["broken_callers"],
            "edited_blocks": br_dict["edited_blocks"],
            "deleted_blocks": br_dict["deleted_blocks"],
            "violations": [v.to_dict() for v in result.violations],
        }

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Dispatch a single JSON-RPC 2.0 MCP message and return a response dict or None."""
        has_id = "id" in msg
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params")

        if not isinstance(method, str) or not method:
            return _jsonrpc_error(msg_id, _JSONRPC_INVALID_REQUEST, "Invalid Request: missing method") if has_id else None

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            client_proto = params.get("protocolVersion") if isinstance(params, dict) else None
            protocol_version = (
                client_proto if isinstance(client_proto, str) and client_proto else MCP_PROTOCOL_VERSION
            )
            return _jsonrpc_result(
                msg_id,
                {
                    "protocolVersion": protocol_version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": __version__},
                },
            )

        if method == "ping":
            return _jsonrpc_result(msg_id, {})

        if method == "tools/list":
            return _jsonrpc_result(msg_id, {"tools": [_verify_tool_definition()]})

        if method == "tools/call":
            if not isinstance(params, dict):
                return _jsonrpc_error(msg_id, _JSONRPC_INVALID_PARAMS, "Invalid params: expected object")
            tool_name = params.get("name")
            arguments = params.get("arguments", {})
            if tool_name != TOOL_VERIFY_CODE_EDIT:
                return _jsonrpc_error(msg_id, _JSONRPC_INVALID_PARAMS, f"Unknown tool: {tool_name!r}")
            if not isinstance(arguments, dict):
                return _jsonrpc_error(msg_id, _JSONRPC_INVALID_PARAMS, "Invalid params: arguments must be an object")
            file_path = arguments.get("file_path")
            if not isinstance(file_path, str) or not file_path.strip():
                return _jsonrpc_error(
                    msg_id,
                    _JSONRPC_INVALID_PARAMS,
                    "Invalid params: 'file_path' must be a non-empty string",
                )

            report = self.verify_code_edit(file_path.strip())
            is_error = report.get("status") in ("BLOCKED", "ERROR")
            return _jsonrpc_result(
                msg_id,
                {
                    "content": [{"type": "text", "text": json.dumps(report, indent=2)}],
                    "structuredContent": report,
                    "isError": is_error,
                },
            )

        if not has_id or method.startswith("notifications/"):
            return None

        return _jsonrpc_error(msg_id, _JSONRPC_METHOD_NOT_FOUND, f"Method not found: {method}")

    def serve(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        """Serve JSON-RPC 2.0 MCP messages over stdio (newline-delimited or Content-Length framed)."""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout

        while True:
            line = in_stream.readline()
            if not line:
                break

            stripped = line.strip()
            if not stripped:
                continue

            use_content_length = False
            lower_line = stripped.lower()
            if lower_line.startswith("content-length:") or lower_line.startswith("content-type:"):
                use_content_length = True
                content_length: int | None = None
                header_line: str = stripped
                parse_failed = False

                while True:
                    if header_line.lower().startswith("content-length:"):
                        raw_len = header_line.split(":", 1)[1].strip()
                        try:
                            parsed_len = int(raw_len)
                            if parsed_len < 0:
                                raise ValueError("negative length")
                            content_length = parsed_len
                        except ValueError:
                            _write_framed(
                                out_stream,
                                _jsonrpc_error(None, _JSONRPC_PARSE_ERROR, f"Invalid Content-Length: {raw_len!r}"),
                                True,
                            )
                            parse_failed = True
                            break

                    hdr = in_stream.readline()
                    if not hdr or hdr in ("\r\n", "\n"):
                        break
                    header_line = hdr.strip()

                if parse_failed:
                    continue
                if content_length is None:
                    _write_framed(
                        out_stream,
                        _jsonrpc_error(None, _JSONRPC_PARSE_ERROR, "Missing Content-Length header"),
                        True,
                    )
                    continue

                raw_body = in_stream.read(content_length)
                if not raw_body:
                    break
            else:
                raw_body = stripped

            try:
                msg = json.loads(raw_body)
            except json.JSONDecodeError as exc:
                _write_framed(
                    out_stream,
                    _jsonrpc_error(None, _JSONRPC_PARSE_ERROR, f"Parse error: {exc}"),
                    use_content_length,
                )
                continue

            if not isinstance(msg, dict):
                _write_framed(
                    out_stream,
                    _jsonrpc_error(None, _JSONRPC_INVALID_REQUEST, "Invalid Request: expected JSON object"),
                    use_content_length,
                )
                continue

            response = self.handle_message(msg)
            if response is not None:
                _write_framed(out_stream, response, use_content_length)


def run_mcp_server(*, root: Path | None = None, config: Config | None = None) -> None:
    """Instantiate and run the stdio MCP server until EOF."""
    server = ZeroLemmaMCPServer(root=root, config=config)
    server.serve()
