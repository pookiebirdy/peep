# game_engines.py — Python 3.11+, ZeroLemma Gate. Roblox Studio (.rbxlx/.rbxmx + Rojo/Luau) and Unity project support.

from __future__ import annotations

import os
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from zerolemma.config import CONFIG_FILENAME, DEFAULT_CONFIG_TOML, Config
from zerolemma.fingerprint import MOVE_SIMILARITY_THRESHOLD, structural_similarity
from zerolemma.language_catalog import get_catalog_language
from zerolemma.rules.base import (
    ActiveSeverity,
    CheckResult,
    FeatureVector,
    FileChange,
    Violation,
)
from zerolemma.universal_engine import (
    check_universal_batch,
    fingerprint_universal_body,
    scan_comments_and_strip,
)

if TYPE_CHECKING:
    from zerolemma.graph import RepoGraphIndex

ROBLOX_XML_EXTENSIONS: frozenset[str] = frozenset({".rbxlx", ".rbxmx"})
ROBLOX_XML_MAX_BYTES: int = 16 * 1024 * 1024  # 16 MB for real XML place/model files
ROBLOX_SCRIPT_CLASSES: frozenset[str] = frozenset({"Script", "LocalScript", "ModuleScript"})

UNITY_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        "library",
        "temp",
        "obj",
        "logs",
        "usersettings",
        "memorycaptures",
        "recordings",
        "builds",
        "build",
    }
)

ROBLOX_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        "packages",
        "devpackages",
        "serverpackages",
    }
)

UNITY_IGNORE_PATTERNS: tuple[str, ...] = (
    "Library/**",
    "Temp/**",
    "Obj/**",
    "Logs/**",
    "UserSettings/**",
    "Builds/**",
    "MemoryCaptures/**",
    "Recordings/**",
    "**/*.meta",
)

ROBLOX_IGNORE_PATTERNS: tuple[str, ...] = (
    "Packages/**",
    "DevPackages/**",
    "ServerPackages/**",
    "*.rbxl.lock",
    "*.rbxlx.lock",
)

_SOURCE_TAG_RE = re.compile(r"<ProtectedString\b[^>]*\bname\s*=\s*['\"]Source['\"][^>]*>", re.IGNORECASE)
_XML_ERR_LINE_RE = re.compile(r"line\s+(\d+)")
_IGNORE_LINE_RE = re.compile(r"^ignore\s*=\s*\[(.*?)\]\s*$", re.MULTILINE | re.DOTALL)


@dataclass(frozen=True, slots=True)
class EmbeddedRobloxScript:
    """Single Luau Script/LocalScript/ModuleScript extracted from a .rbxlx or .rbxmx XML file."""

    explorer_path: str
    class_name: str
    name: str
    xml_line: int
    source: str


ROBLOX_PROJECT_MARKERS: tuple[str, ...] = (
    "default.project.json",
    "wally.toml",
    "aftman.toml",
    "rokit.toml",
    "selene.toml",
)

ROBLOX_SCRIPT_SEARCH_DIRS: tuple[str, ...] = (
    "src",
    "game",
    "scripts",
    "ServerScriptService",
    "ReplicatedStorage",
    "StarterPlayer",
)


@dataclass(frozen=True, slots=True)
class GameEngineInfo:
    """Detected Roblox Studio or Unity workspace metadata."""

    id: str
    name: str
    detected: bool
    details: tuple[str, ...] = ()
    binary_rbxl_only: bool = False
    workflow_mode: str = ""


def is_roblox_xml_file(path: Path | str) -> bool:
    """Return True if `path` is a Roblox Studio XML place (.rbxlx) or model (.rbxmx)."""
    return Path(path).suffix.lower() in ROBLOX_XML_EXTENSIONS


def is_unity_project_root(root: Path) -> bool:
    """Fast O(1) check whether `root` is a Unity project directory."""
    return (root / "Assets").is_dir() and (
        (root / "ProjectSettings").is_dir() or (root / "Packages" / "manifest.json").is_file()
    )


def is_roblox_project_root(root: Path) -> bool:
    """Fast O(1) check whether `root` is a Roblox Studio / Rojo / Wally workspace."""
    if any((root / marker).is_file() for marker in ROBLOX_PROJECT_MARKERS):
        return True
    try:
        with os.scandir(root) as it:
            for entry in it:
                low = entry.name.lower()
                if low.endswith((".rbxlx", ".rbxmx", ".rbxl", ".rbxm", ".luau")):
                    return True
    except OSError:
        return False
    return False


def detect_game_engines(root: Path) -> list[GameEngineInfo]:
    """Inspect `root` for Roblox Studio and Unity project layouts."""
    base = Path(root).resolve()
    found: list[GameEngineInfo] = []

    # 1. Roblox Studio / Rojo / Argon / .rbxlx / .rbxmx
    rb_details: list[str] = []
    has_rojo = (base / "default.project.json").is_file()
    if has_rojo:
        rb_details.append("Rojo/Argon (default.project.json)")
    if (base / "wally.toml").is_file():
        rb_details.append("Wally packages")
    if (base / "aftman.toml").is_file() or (base / "rokit.toml").is_file():
        rb_details.append("Roblox toolchain")

    rbxlx_count = 0
    rbxl_count = 0
    luau_count = 0
    try:
        with os.scandir(base) as it:
            for entry in it:
                low = entry.name.lower()
                if low.endswith((".rbxlx", ".rbxmx")):
                    rbxlx_count += 1
                elif low.endswith((".rbxl", ".rbxm")):
                    rbxl_count += 1
                elif low.endswith(".luau"):
                    luau_count += 1
    except OSError:
        pass

    if luau_count == 0 or rbxlx_count == 0:
        for sub_name in ROBLOX_SCRIPT_SEARCH_DIRS:
            sub_dir = base / sub_name
            if not sub_dir.is_dir():
                continue
            for _root, dirs, files in os.walk(sub_dir):
                dirs[:] = [d for d in dirs if d.lower() not in ROBLOX_IGNORED_DIRS and not d.startswith(".")]
                for fname in files:
                    low = fname.lower()
                    if low.endswith(".luau"):
                        luau_count += 1
                    elif low.endswith((".rbxlx", ".rbxmx")):
                        rbxlx_count += 1
                    elif low.endswith((".rbxl", ".rbxm")):
                        rbxl_count += 1
                if luau_count >= 1 and rbxlx_count >= 1:
                    break

    if rbxlx_count:
        rb_details.append(f"{rbxlx_count} XML place/model (.rbxlx/.rbxmx)")
    if luau_count:
        rb_details.append(f"{luau_count} .luau script(s)")
    binary_only = bool(rbxl_count and not rbxlx_count and not has_rojo and luau_count == 0)
    if binary_only:
        rb_details.append(f"{rbxl_count} binary .rbxl (save as .rbxlx or use Rojo for live script diffing)")

    if rb_details:
        if has_rojo:
            mode = "rojo"
        elif rbxlx_count:
            mode = "rbxlx"
        elif luau_count:
            mode = "luau_scripts"
        elif binary_only:
            mode = "binary_rbxl_only"
        else:
            mode = "roblox"
        found.append(
            GameEngineInfo(
                id="roblox-studio",
                name="Roblox Studio",
                detected=True,
                details=tuple(rb_details),
                binary_rbxl_only=binary_only,
                workflow_mode=mode,
            )
        )

    # 2. Unity Editor
    if is_unity_project_root(base):
        u_details: list[str] = ["Assets/"]
        pv = base / "ProjectSettings" / "ProjectVersion.txt"
        if pv.is_file():
            try:
                first_line = pv.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
                if first_line:
                    u_details.append(first_line)
            except (OSError, IndexError):
                u_details.append("ProjectSettings/")
        found.append(
            GameEngineInfo(
                id="unity",
                name="Unity",
                detected=True,
                details=tuple(u_details),
                workflow_mode="unity",
            )
        )

    return found


def _locate_source_tag_lines(xml_source: str) -> list[int]:
    """Return 1-based line numbers of every `<ProtectedString name="Source">` tag in document order."""
    lines: list[int] = []
    for match in _SOURCE_TAG_RE.finditer(xml_source):
        lines.append(xml_source.count("\n", 0, match.start()) + 1)
    return lines


def extract_roblox_xml_scripts(
    xml_source: str,
) -> tuple[dict[str, EmbeddedRobloxScript], tuple[int, str] | None]:
    """Extract all Script, LocalScript, and ModuleScript sources from a .rbxlx or .rbxmx XML document."""
    cleaned_xml = xml_source.lstrip("\ufeff")
    if not cleaned_xml.strip():
        return {}, None

    try:
        root = ET.fromstring(cleaned_xml)
    except ET.ParseError as exc:
        msg = str(exc)
        line_match = _XML_ERR_LINE_RE.search(msg)
        line_no = int(line_match.group(1)) if line_match else 1
        return {}, (line_no, f"Malformed Roblox XML: {msg}")

    tag_lines = _locate_source_tag_lines(cleaned_xml)
    tag_cursor = [0]
    scripts: dict[str, EmbeddedRobloxScript] = {}
    used_paths: dict[str, int] = {}

    def _item_name(item_elem: ET.Element, fallback: str) -> str:
        props = item_elem.find("Properties")
        if props is not None:
            for child in props:
                if child.attrib.get("name") == "Name" and child.text:
                    cleaned = child.text.strip()
                    if cleaned:
                        return cleaned
        return fallback

    def _item_source(item_elem: ET.Element) -> tuple[str | None, int]:
        props = item_elem.find("Properties")
        if props is None:
            return None, 1
        for child in props:
            if child.tag == "ProtectedString" and child.attrib.get("name") == "Source":
                idx = tag_cursor[0]
                tag_cursor[0] += 1
                xml_line = tag_lines[idx] if idx < len(tag_lines) else 1
                return (child.text or ""), xml_line
        return None, 1

    def _walk(elem: ET.Element, prefix: list[str]) -> None:
        for child in elem:
            if child.tag != "Item":
                continue
            cls = child.attrib.get("class", "Instance")
            name = _item_name(child, cls)
            path_parts = [*prefix, name]

            if cls in ROBLOX_SCRIPT_CLASSES:
                src, xml_line = _item_source(child)
                if src is not None:
                    base_path = "/".join(path_parts)
                    count = used_paths.get(base_path, 0) + 1
                    used_paths[base_path] = count
                    unique_path = base_path if count == 1 else f"{base_path}#{count}"
                    scripts[unique_path] = EmbeddedRobloxScript(
                        explorer_path=unique_path,
                        class_name=cls,
                        name=name,
                        xml_line=xml_line,
                        source=src,
                    )
            else:
                # Advance tag_cursor if any non-script element somehow owns a ProtectedString Source
                props = child.find("Properties")
                if props is not None:
                    for prop in props:
                        if prop.tag == "ProtectedString" and prop.attrib.get("name") == "Source":
                            tag_cursor[0] += 1

            _walk(child, path_parts)

    _walk(root, [])
    return scripts, None


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def check_roblox_xml_change(
    change: FileChange,
    *,
    config: Config,
    graph: RepoGraphIndex | None = None,
) -> CheckResult:
    """Run all sabotage rules across every embedded Luau script inside a .rbxlx or .rbxmx file."""
    t0 = time.perf_counter()
    before_scripts, before_err = extract_roblox_xml_scripts(change.before_source)
    after_scripts, after_err = extract_roblox_xml_scripts(change.after_source)

    if after_err is not None and before_err is None:
        err_line, err_msg = after_err
        viol = (
            [
                Violation(
                    rule="ZL000",
                    name="SYNTAX_BROKEN",
                    severity=_active_severity(config, "ZL000"),
                    file=change.file_path,
                    line=err_line,
                    symbol="",
                    message=err_msg,
                    fix_hint="Fix the broken XML tags in the Roblox .rbxlx/.rbxmx file before saving.",
                    snippet=change.after_source.splitlines()[err_line - 1].strip()
                    if 0 < err_line <= len(change.after_source.splitlines())
                    else "",
                )
            ]
            if config.is_rule_enabled("ZL000")
            else []
        )
        return CheckResult(
            file=change.file_path,
            language="luau",
            violations=viol,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            feature_vector=FeatureVector(syntax_errors=len(viol)),
        )

    luau_cat = get_catalog_language("luau")
    assert luau_cat is not None

    # Match deleted vs newly added embedded scripts via structural Luau fingerprinting so moves/renames pass CLEAN.
    removed_keys = [k for k in before_scripts if k not in after_scripts]
    added_keys = [k for k in after_scripts if k not in before_scripts]

    added_fps = {}
    for k in added_keys:
        _, stripped = scan_comments_and_strip(after_scripts[k].source, luau_cat)
        added_fps[k] = fingerprint_universal_body(stripped)

    claimed_added: set[str] = set()
    moved_pairs: list[tuple[EmbeddedRobloxScript, EmbeddedRobloxScript]] = []
    truly_deleted: list[EmbeddedRobloxScript] = []

    for r_key in removed_keys:
        b_script = before_scripts[r_key]
        _, b_stripped = scan_comments_and_strip(b_script.source, luau_cat)
        b_fp = fingerprint_universal_body(b_stripped)
        best_match: str | None = None
        best_score = 0.0
        if b_fp.token_count >= 3:
            for a_key in added_keys:
                if a_key in claimed_added:
                    continue
                score = structural_similarity(b_fp, added_fps[a_key])
                if score >= MOVE_SIMILARITY_THRESHOLD and score > best_score:
                    best_score = score
                    best_match = a_key
        if best_match is not None:
            claimed_added.add(best_match)
            moved_pairs.append((b_script, after_scripts[best_match]))
        else:
            truly_deleted.append(b_script)

    violations: list[Violation] = []
    if config.is_rule_enabled("ZL002"):
        zl002_sev = _active_severity(config, "ZL002")
        for deleted in truly_deleted:
            if config.is_symbol_allowed_deleted(deleted.explorer_path) or config.is_symbol_allowed_deleted(deleted.name):
                continue
            violations.append(
                Violation(
                    rule="ZL002",
                    name="SYMBOL_DELETED",
                    severity=zl002_sev,
                    file=change.file_path,
                    line=deleted.xml_line,
                    symbol=f"{deleted.explorer_path} [{deleted.class_name}]",
                    message=(
                        f"Deleted Roblox {deleted.class_name} '{deleted.explorer_path}' "
                        f"(was at line {deleted.xml_line})"
                    ),
                    fix_hint=(
                        f"Restore {deleted.class_name} '{deleted.explorer_path}', or allow its removal "
                        "in zerolemma.toml under allow_deleted_symbols."
                    ),
                    snippet=f"<Item class=\"{deleted.class_name}\"> {deleted.explorer_path}",
                )
            )

    # Diff every surviving (and moved/renamed) embedded Luau script through the full universal Luau engine.
    script_pairs: list[tuple[EmbeddedRobloxScript, EmbeddedRobloxScript]] = [
        (before_scripts[k], after_scripts[k])
        for k in before_scripts
        if k in after_scripts and before_scripts[k].source != after_scripts[k].source
    ]
    script_pairs.extend(
        (b_sc, a_sc) for b_sc, a_sc in moved_pairs if b_sc.source != a_sc.source
    )

    if script_pairs:
        sub_changes = [
            (
                FileChange(
                    file_path=f"{change.file_path}::{a_sc.explorer_path}.luau",
                    before_source=b_sc.source,
                    after_source=a_sc.source,
                    language="luau",
                ),
                "luau",
            )
            for b_sc, a_sc in script_pairs
        ]
        sub_results = check_universal_batch(sub_changes, config=config, graph=graph)
        for (_b_sc, a_sc), sub_res in zip(script_pairs, sub_results):
            for v in sub_res.violations:
                qualified_sym = (
                    f"{a_sc.explorer_path}::{v.symbol}" if v.symbol else a_sc.explorer_path
                )
                mapped_line = a_sc.xml_line + max(0, v.line - 1)
                violations.append(
                    replace(
                        v,
                        file=change.file_path,
                        line=mapped_line,
                        symbol=qualified_sym,
                        message=f"[{a_sc.explorer_path}] {v.message}",
                    )
                )

    violations.sort(key=lambda v: (0 if v.severity == "error" else 1, v.line, v.rule))
    return CheckResult(
        file=change.file_path,
        language="luau",
        violations=violations,
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        feature_vector=FeatureVector(
            symbol_loss_count=sum(1 for v in violations if v.rule == "ZL002"),
            moves_detected=len(moved_pairs),
            syntax_errors=sum(1 for v in violations if v.rule == "ZL000"),
        ),
    )


def _merge_config_ignores(root: Path, extra_ignores: tuple[str, ...]) -> Path:
    """Create or update `zerolemma.toml` with engine-specific ignore patterns idempotently."""
    from zerolemma.snapshots import _write_text_atomic

    toml_path = Path(root).resolve() / CONFIG_FILENAME
    if not toml_path.is_file():
        merged_list = ["dist/**", "build/**", "node_modules/**", *extra_ignores]
        formatted = ", ".join(f'"{pat}"' for pat in dict.fromkeys(merged_list))
        content = DEFAULT_CONFIG_TOML.replace(
            'ignore = ["dist/**", "build/**", "node_modules/**"]',
            f"ignore = [{formatted}]",
        )
        _write_text_atomic(toml_path, content)
        return toml_path

    raw = toml_path.read_text(encoding="utf-8")
    match = _IGNORE_LINE_RE.search(raw)
    if match:
        existing_items = re.findall(r'"([^"]+)"|\'([^\']+)\'', match.group(1))
        current = [a or b for a, b in existing_items]
        merged = list(dict.fromkeys([*current, *extra_ignores]))
        replacement = "ignore = [" + ", ".join(f'"{pat}"' for pat in merged) + "]"
        updated = raw[: match.start()] + replacement + raw[match.end() :]
        _write_text_atomic(toml_path, updated)
    return toml_path


def connect_roblox_studio(root: Path) -> tuple[list[Path], str]:
    """One-click Roblox Studio connection: ignores Wally/lock files, wires Luau + .rbxlx/.rbxmx guard rules."""
    from zerolemma.ai_feedback import install_agent_rules, save_setup_state

    base = Path(root).resolve()
    toml_path = _merge_config_ignores(base, ROBLOX_IGNORE_PATTERNS)
    rule_paths = install_agent_rules(base, extra_rule_files=["knowledge.md"])
    all_paths = [toml_path, *rule_paths]
    save_setup_state(
        base,
        tools=["Roblox Studio"],
        connected_files=[p.relative_to(base).as_posix() for p in all_paths],
        skipped=False,
    )

    engines = [e for e in detect_game_engines(base) if e.id == "roblox-studio"]
    if engines and engines[0].binary_rbxl_only:
        tip = (
            "Binary .rbxl detected. Roblox Studio binary places cannot be diffed on disk — "
            "click File -> Save to File As -> .rbxlx OR sync scripts with Rojo/Argon (recommended for live auto-revert)."
        )
    elif engines and engines[0].workflow_mode == "rojo":
        tip = (
            "Rojo/Argon detected: guarding .luau scripts live (auto-reverts sync straight back into Studio) "
            "and embedded Script/LocalScript/ModuleScript code inside .rbxlx/.rbxmx."
        )
    else:
        tip = (
            "Guarding Roblox .luau scripts AND embedded Script/LocalScript/ModuleScript code inside .rbxlx/.rbxmx "
            "(tip: Rojo/Argon hot-reloads reverts into Studio; standalone .rbxlx files need a Studio reopen after revert)."
        )
    return all_paths, tip


def connect_unity(root: Path) -> tuple[list[Path], str]:
    """One-click Unity connection: ignores Library/Temp/Logs/.meta, guards Assets/**/*.cs & Unity shaders."""
    from zerolemma.ai_feedback import install_agent_rules, save_setup_state

    base = Path(root).resolve()
    toml_path = _merge_config_ignores(base, UNITY_IGNORE_PATTERNS)
    rule_paths = install_agent_rules(base, extra_rule_files=["knowledge.md"])
    all_paths = [toml_path, *rule_paths]
    save_setup_state(
        base,
        tools=["Unity"],
        connected_files=[p.relative_to(base).as_posix() for p in all_paths],
        skipped=False,
    )
    tip = (
        "Guarding Unity C# (Assets/**/*.cs, [SerializeField], MonoBehaviour) & shaders (.shader/.cginc/.compute); "
        "Library/, Temp/, Logs/, and *.meta safely excluded."
    )
    return all_paths, tip
