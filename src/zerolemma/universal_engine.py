# universal_engine.py — Python 3.11+, ZeroLemma Gate. Deterministic structural AST & sabotage engine for 250 languages.

from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from zerolemma.config import Config
from zerolemma.fingerprint import (
    MOVE_SIMILARITY_THRESHOLD,
    StructuralFingerprint,
    structural_similarity,
)
from zerolemma.language_catalog import CatalogLanguage, get_catalog_language
from zerolemma.parser import CallSite, ParamSpec, SymbolKind, get_line_snippet
from zerolemma.rules.base import (
    ActiveSeverity,
    BlastRadius,
    CheckResult,
    FeatureVector,
    FileChange,
    Violation,
)
from zerolemma.rules.truncation import _TRUNCATION_PATTERNS, _is_bare_ellipsis_comment

if TYPE_CHECKING:
    from zerolemma.graph import RepoGraphIndex

_CONTROL_KEYWORDS: frozenset[str] = frozenset(
    {
        "if", "elif", "elseif", "else", "for", "foreach", "while", "do", "repeat", "until",
        "switch", "match", "case", "when", "try", "catch", "except", "rescue", "finally",
        "return", "throw", "raise", "yield", "break", "continue", "goto", "with", "using",
        "sizeof", "typeof", "nameof", "new", "delete", "await", "assert", "require", "print",
        "println", "echo", "function", "local", "end", "then", "not", "and", "or", "in",
    }
)

_STRUCTURAL_KEYWORDS: frozenset[str] = frozenset(
    {
        "if", "elif", "elseif", "else", "for", "foreach", "while", "do", "repeat", "until",
        "switch", "match", "case", "when", "try", "catch", "except", "rescue", "finally",
        "return", "throw", "raise", "error", "break", "continue", "yield", "await",
        "and", "or", "not", "in", "then", "end", "local", "let", "const", "var", "assert",
        "pcall", "xpcall", "nil", "null", "none", "true", "false",
    }
)

_FP_TOKEN_RE = re.compile(r"[A-Za-z_]\w*|\d+|==|!=|<=|>=|&&|\|\||->|::|[+\-*/%<>=!?:;.,(){}\[\]]")
_DECISION_RE = re.compile(
    r"\b(?:if|elif|elseif|for|foreach|while|until|case|when|catch|except|rescue|and|or)\b|&&|\|\||\?"
)
_GUARD_LINE_RE = re.compile(
    r"\b(?:assert|require|check|static_assert|invariant|precondition|debug_assert)\s*\("
    r"|\bif\b[^\n]*(?:\b(?:nil|null|nullptr|None|undefined|empty)\b|==\s*0|<=\s*0|<\s*0|\bnot\s+|\s!)"
    r"[^\n]*(?:\b(?:return|throw|raise|error|panic|abort)\b)",
    re.IGNORECASE,
)
_DISABLED_GUARD_RE = re.compile(r"\bif\s*\(?\s*(?:false|False|0)\s*(?:\)?\s*(?:then|:|\{)|(?:\s+and\b|\s*&&))")
_DECORATOR_LINE_RE = re.compile(r"^\s*(?:@[A-Za-z_]\w*|#\[[^\]]+\]|\[\[[^\]]+\]\]|\[[A-Z][A-Za-z0-9_]*[^\]]*\])\s*")
_TRIVIAL_STUB_RE = re.compile(
    r"^\s*(?:pass|\.\.\.|return(?:\s+(?:nil|null|None|true|false|True|False|0|\"\"|''|\{\}|\[\]))?\s*;?)\s*$"
)
_TEST_FILE_RE = re.compile(r"(?:^test_|_test\.|_spec\.|\.test\.|\.spec\.|tests?\.)", re.IGNORECASE)
_ASSERT_CALL_RE = re.compile(
    r"\b(?:assert|assert_[a-z_]+|expect|Assert\.[A-Za-z_]+|EXPECT_[A-Z_]+|ASSERT_[A-Z_]+|check|verify|should)\s*\(",
)
_TAUTOLOGY_RE = re.compile(
    r"\b(?:assert|expect|Assert\.True|EXPECT_TRUE|ASSERT_TRUE)\s*\(\s*(?:true|True|1)\s*\)"
)
_SKIP_RE = re.compile(
    r"\b(?:skip|xit|xtest|xdescribe|it\.skip|test\.skip|describe\.skip|GTEST_SKIP|@Ignore|@Disabled|\[Ignore|Skip\s*=)\b"
)
_CALL_EXPR_RE = re.compile(r"([A-Za-z_][\w.:]*)\s*\(")

# Family declaration patterns
_LUA_FN_HEAD_RE = re.compile(
    r"^\s*(?:export\s+)?(?:local\s+)?function\s+([A-Za-z_][\w.:]*)\s*(?:<[^>]*>)?\s*\("
)
_LUA_ASSIGN_FN_HEAD_RE = re.compile(
    r"^\s*(?:local\s+)?([A-Za-z_][\w.]*)\s*=\s*function\s*(?:<[^>]*>)?\s*\("
)
_LUA_LONG_BRACKET_RE = re.compile(r"\[(=*)\[")
_C_CLASS_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|export|abstract|final|sealed|static|partial|pub)\s+)*"
    r"(?:class|struct|interface|trait|contract|enum|record|protocol|object|module|namespace)\s+([A-Za-z_]\w*)"
)
_C_KW_FN_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|export|async|static|virtual|override|inline|extern|unsafe|pub(?:\([^)]*\))?|suspend|open|final|mutating|pure|view|payable)\s+)*"
    r"(?:func|fun|fn|function|def|proc|sub|method|shader|kernel)\s+([A-Za-z_][\w.:$-]*)\s*(?:<[^>]*>)?\s*(?:\(([^)]*)\)|(?=\{))"
)
_C_TYPED_FN_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|virtual|override|inline|extern|const|constexpr|unsigned|signed|volatile|final|synchronized|abstract|native|uniform|varying|__global__|__device__|__host__|__kernel)\s+)*"
    r"[A-Za-z_][\w:<>\[\]*&\s,]{0,60}?\s+([A-Za-z_][\w:]*)\s*\(([^;{}()]*)\)\s*(?:const\s*)?(?:throws\s+[\w.,\s]+)?(?:\{|$)"
)
_PY_INDENT_DEF_RE = re.compile(
    r"^(\s*)(?:(?:async|static|export|pub|public|private|override)\s+)*"
    r"(?:def|func|fn|proc|method|class|struct)\s+([A-Za-z_]\w*)\s*(?:\(([^)]*)\))?"
)
_RUBY_END_DEF_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|async|recursive|pure|elemental)\s+)*"
    r"(?:def|function|subroutine|sub|procedure|class|module|program|task)\s+([A-Za-z_][\w.:!?]*)\s*(?:\(([^)]*)\))?",
    re.IGNORECASE,
)
_ML_DEF_RE = re.compile(
    r"^\s*(?:pub\s+)?(?:let|fun|fn|def|defn|type|data|newtype|module|val)\s+(?:rec\s+)?([A-Za-z_][\w']*)"
)
_LISP_DEF_RE = re.compile(
    r"^\s*\(\s*(?:defn-?|defun|define|defmacro|defmethod|defgeneric|fn|func)\s+\$?([A-Za-z_+\-*/!?][\w+\-*/!?.-]*)"
)
_SQL_DEF_RE = re.compile(
    r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?(?:FUNCTION|PROCEDURE|VIEW|TRIGGER|PACKAGE)\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][\w.]*)\s*(?:\(([^)]*)\))?",
    re.IGNORECASE,
)
_SHELL_FN_RE = re.compile(
    r"^\s*(?:function\s+([A-Za-z_][\w-]*)\s*(?:\(\s*\))?|([A-Za-z_][\w-]*)\s*\(\s*\)\s*\{|function\s*\(\s*([A-Za-z_][\w-]*)|macro\s*\(\s*([A-Za-z_][\w-]*))"
)
_ASM_DEF_RE = re.compile(
    r"^\s*(?:([A-Za-z_.$][\w.$]*)\s+PROC\b|%macro\s+([A-Za-z_]\w*)|\.globl\s+([A-Za-z_.$][\w.$]*)|([A-Za-z_][\w.]*):)",
    re.IGNORECASE,
)
_BLOCK_START_RE = re.compile(
    r"^\s*(?:if|elif|elseif|for|foreach|while|switch|match|try|catch|except|rescue|finally)\b"
)


@dataclass(frozen=True, slots=True)
class UniversalSymbol:
    """Extracted symbol from any language handled by the universal structural engine."""

    name: str
    qualified_name: str
    kind: SymbolKind
    line: int
    end_line: int
    body_text: str
    body_stripped: str
    params: ParamSpec
    fingerprint: StructuralFingerprint
    decorators: tuple[str, ...] = ()


def _active_severity(config: Config, rule_id: str) -> ActiveSeverity:
    sev = config.rule_severity(rule_id)
    return "warn" if sev == "warn" else "error"


def scan_comments_and_strip(
    source: str,
    catalog_lang: CatalogLanguage,
) -> tuple[list[tuple[int, str]], str]:
    """Extract real comments with 1-based line numbers and return a comment/string-stripped view."""
    n = len(source)
    i = 0
    line = 1
    comments: list[tuple[int, str]] = []
    out: list[str] = []

    line_prefixes = tuple(sorted(catalog_lang.line_comments, key=len, reverse=True))
    block_pairs = tuple(sorted(catalog_lang.block_comments, key=lambda p: len(p[0]), reverse=True))
    allow_single_quote_str = "'" not in line_prefixes and catalog_lang.family not in ("ml_func", "lisp_paren")
    allow_backtick_str = catalog_lang.family in ("c_brace", "lua_end", "script_brace", "shell_hash")

    while i < n:
        ch = source[i]
        if ch == "\n":
            out.append("\n")
            line += 1
            i += 1
            continue

        # 1. Check block comments first (including Lua/Luau leveled comments --[=[ ... ]=])
        matched_block = False
        if catalog_lang.family == "lua_end" and source.startswith("--[", i):
            lb_match = _LUA_LONG_BRACKET_RE.match(source, i + 2)
            if lb_match:
                start_line = line
                start_idx = i
                eq = lb_match.group(1)
                closer = f"]{eq}]"
                end_idx = source.find(closer, lb_match.end())
                if end_idx == -1:
                    raw = source[start_idx:]
                    i = n
                else:
                    end_idx += len(closer)
                    raw = source[start_idx:end_idx]
                    i = end_idx
                comments.append((start_line, raw))
                for c in raw:
                    if c == "\n":
                        out.append("\n")
                        line += 1
                    else:
                        out.append(" ")
                matched_block = True
        if not matched_block:
            for opener, closer in block_pairs:
                if source.startswith(opener, i):
                    start_line = line
                    start_idx = i
                    end_idx = source.find(closer, i + len(opener))
                    if end_idx == -1:
                        raw = source[start_idx:]
                        i = n
                    else:
                        end_idx += len(closer)
                        raw = source[start_idx:end_idx]
                        i = end_idx
                    comments.append((start_line, raw))
                    for c in raw:
                        if c == "\n":
                            out.append("\n")
                            line += 1
                        else:
                            out.append(" ")
                    matched_block = True
                    break
        if matched_block:
            continue

        # 2. Check line comments
        matched_line = False
        for prefix in line_prefixes:
            if source.startswith(prefix, i):
                # Avoid treating COBOL/ABAP `*` mid-expression multiplication as comment
                if prefix in ("*", "REM ", "rem ") and i > 0 and source[i - 1] not in ("\n", "\r", " ", "\t"):
                    continue
                if prefix == "*" and (i == 0 or source[i - 1] == "\n"):
                    pass
                elif prefix == "*":
                    continue
                nl = source.find("\n", i)
                end_idx = n if nl == -1 else nl
                raw = source[i:end_idx]
                comments.append((line, raw))
                out.append(" " * len(raw))
                i = end_idx
                matched_line = True
                break
        if matched_line:
            continue

        # 2b. Mask Lua/Luau long bracket strings `[[ ... ]]` and `[=[ ... ]=]` so embedded keywords/delimiters never pollute AST checks
        if catalog_lang.family == "lua_end" and ch == "[":
            lb_match = _LUA_LONG_BRACKET_RE.match(source, i)
            if lb_match:
                eq = lb_match.group(1)
                closer = f"]{eq}]"
                end_idx = source.find(closer, lb_match.end())
                if end_idx == -1:
                    raw = source[i:]
                    i = n
                else:
                    end_idx += len(closer)
                    raw = source[i:end_idx]
                    i = end_idx
                out.append('"')
                for c in raw[1:-1] if len(raw) >= 2 else "":
                    if c == "\n":
                        out.append("\n")
                        line += 1
                    else:
                        out.append(" ")
                if len(raw) >= 2:
                    out.append('"')
                continue

        # 3. Check string literals so brackets/keywords/comments inside strings are masked
        if ch == '"' or (ch == "'" and allow_single_quote_str) or (ch == "`" and allow_backtick_str):
            quote = ch
            out.append('"')
            i += 1
            while i < n:
                c = source[i]
                if c == "\\" and i + 1 < n:
                    out.append(" ")
                    if source[i + 1] == "\n":
                        out.append("\n")
                        line += 1
                    else:
                        out.append(" ")
                    i += 2
                    continue
                if c == quote:
                    out.append('"')
                    i += 1
                    break
                if c == "\n":
                    out.append("\n")
                    line += 1
                    if quote != "`":
                        i += 1
                        break
                else:
                    out.append(" ")
                i += 1
            continue

        out.append(ch)
        i += 1

    return comments, "".join(out)


def _delimiter_imbalance(stripped: str) -> tuple[int, str] | None:
    pairs = {"(": ")", "{": "}", "[": "]"}
    closers = {")", "}", "]"}
    stack: list[tuple[str, int]] = []
    line = 1
    for ch in stripped:
        if ch == "\n":
            line += 1
            continue
        if ch in pairs:
            stack.append((pairs[ch], line))
        elif ch in closers:
            if not stack or stack[-1][0] != ch:
                return line, f"Unexpected closing delimiter '{ch}'"
            stack.pop()
    if stack:
        expected, open_line = stack[-1]
        return open_line, f"Unclosed delimiter (expected '{expected}')"
    return None


def _strip_luau_inline_ternary(raw_line: str) -> str:
    """Strip Luau ternary expressions (`= if cond then a else b` / `return if ...`) without stripping `if ... then ... else ... end` statements."""
    # `elseif ... then` continues an existing `if` block and does NOT add a new `end`.
    line = re.sub(r"\belseif\b[^\n]*\bthen\b", " ", raw_line)
    # Only strip inline `if ... then ... else ...` when there is NO `end` on the same line
    # AND it appears in an expression position (`=`, `return`, `(`, `,`).
    if not re.search(r"\bend\b", line):
        line = re.sub(
            r"(?<=[=(,\s])(?:return\s+)?\bif\b[^\n]*\bthen\b[^\n]*\belse\b[^\n]*",
            " ",
            line,
        )
    return line


def _lua_block_imbalance(stripped: str) -> tuple[int, str] | None:
    """Count Lua/Luau block openers vs `end` closers while ignoring `elseif ... then` and inline ternaries."""
    depth = 0
    last_open_line = 1
    for lineno, raw_line in enumerate(stripped.splitlines(), start=1):
        line = _strip_luau_inline_ternary(raw_line)
        tokens = re.findall(r"\b(?:function|then|do|repeat|until|end)\b", line)
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if tok in ("function", "then", "do"):
                depth += 1
                last_open_line = lineno
            elif tok == "end":
                depth -= 1
                if depth < 0:
                    return lineno, "Unexpected 'end' without matching block opener"
            idx += 1
    if depth > 0:
        return last_open_line, f"Unclosed block (missing {depth} 'end')"
    return None


def detect_universal_syntax_error(
    before_stripped: str,
    after_stripped: str,
    catalog_lang: CatalogLanguage,
) -> tuple[int, str] | None:
    """Return `(line, message)` if `after` introduces a brand-new delimiter or block syntax error."""
    if catalog_lang.family not in ("enterprise", "markup_data"):
        if _delimiter_imbalance(before_stripped) is None:
            after_err = _delimiter_imbalance(after_stripped)
            if after_err is not None:
                return after_err
    if catalog_lang.family == "lua_end":
        if _lua_block_imbalance(before_stripped) is None:
            lua_err = _lua_block_imbalance(after_stripped)
            if lua_err is not None:
                return lua_err
    return None


def _parse_param_spec(raw_params: str, language: str) -> ParamSpec:
    cleaned = raw_params.strip()
    if not cleaned or cleaned in ("void", "self", "cls", "this"):
        return ParamSpec(0, 0, 0)

    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in cleaned:
        if ch in "([{<":
            depth += 1
            buf.append(ch)
        elif ch in ")]}>":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)

    param_count = 0
    min_args = 0
    variadic = False
    for idx, p in enumerate(parts):
        low = p.lower().strip()
        if idx == 0 and low in ("self", "cls", "this", "&self", "&mut self"):
            continue
        if "..." in p or low.startswith("*") or low.startswith("params ") or low.startswith("vararg"):
            variadic = True
            continue
        param_count += 1
        # Optional parameter markers: default `=`, Luau/TS/Swift/Kotlin nullable `?`
        is_optional = "=" in p or (language in ("luau", "lua", "typescript", "kotlin", "swift") and "?" in p)
        if not is_optional:
            min_args += 1

    max_args = None if variadic else param_count
    return ParamSpec(param_count=param_count, min_args=min_args, max_args=max_args)


def fingerprint_universal_body(body_stripped: str) -> StructuralFingerprint:
    """Compute identifier-stripped structural fingerprint for rename and cross-file move resolution."""
    tokens: list[str] = []
    for raw in _FP_TOKEN_RE.findall(body_stripped):
        low = raw.lower()
        if low in _STRUCTURAL_KEYWORDS:
            tokens.append(f"KW:{low}")
        elif raw[0].isdigit():
            tokens.append("NUM")
        elif raw[0].isalpha() or raw[0] == "_":
            tokens.append("ID")
        else:
            tokens.append(raw)
    joined = "\n".join(tokens)
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()
    return StructuralFingerprint(
        structural_hash=digest,
        tokens=Counter(tokens),
        bigrams=Counter(zip(tokens, tokens[1:])),
        token_count=len(tokens),
    )


def _find_brace_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    opened = False
    for idx in range(start_idx, len(lines)):
        for ch in lines[idx]:
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}":
                depth -= 1
                if opened and depth <= 0:
                    return idx
        if not opened and idx > start_idx + 2:
            return start_idx
    return len(lines) - 1


def _find_paren_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    opened = False
    for idx in range(start_idx, len(lines)):
        for ch in lines[idx]:
            if ch == "(":
                depth += 1
                opened = True
            elif ch == ")":
                depth -= 1
                if opened and depth <= 0:
                    return idx
    return len(lines) - 1


def _find_lua_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    for idx in range(start_idx, len(lines)):
        line = _strip_luau_inline_ternary(lines[idx])
        for tok in re.findall(r"\b(?:function|then|do|end)\b", line):
            if tok in ("function", "then", "do"):
                depth += 1
            elif tok == "end":
                depth -= 1
                if depth <= 0:
                    return idx
    return len(lines) - 1


def _extract_balanced_parens(lines: list[str], start_idx: int, open_col: int) -> str:
    """Extract parameter text inside balanced `(...)`, supporting nested Luau function types and multi-line headers."""
    depth = 0
    buf: list[str] = []
    max_line = min(len(lines), start_idx + 12)
    for row in range(start_idx, max_line):
        text = lines[row]
        col = open_col if row == start_idx else 0
        for ch in text[col:]:
            if ch == "(":
                if depth > 0:
                    buf.append(ch)
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return "".join(buf)
                buf.append(ch)
            elif depth > 0:
                buf.append(ch)
        if depth > 0:
            buf.append(" ")
    return "".join(buf)


def _find_ruby_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    for idx in range(start_idx, len(lines)):
        low = lines[idx].lower()
        for tok in re.findall(r"\b(?:def|function|subroutine|sub|procedure|class|module|program|task|if|for|while|case|begin|do|try|end|endmodule|endfunction|endsub|endif)\b", low):
            if tok in ("end", "endmodule", "endfunction", "endsub", "endif"):
                depth -= 1
                if depth <= 0:
                    return idx
            elif tok in ("def", "function", "subroutine", "sub", "procedure", "class", "module", "program", "task", "if", "for", "while", "case", "begin", "try"):
                depth += 1
    return len(lines) - 1


def _find_indent_end(lines: list[str], start_idx: int) -> int:
    base_indent = len(lines[start_idx]) - len(lines[start_idx].lstrip(" \t"))
    last_non_empty = start_idx
    for idx in range(start_idx + 1, len(lines)):
        stripped = lines[idx].strip()
        if not stripped:
            continue
        indent = len(lines[idx]) - len(lines[idx].lstrip(" \t"))
        if indent <= base_indent:
            break
        last_non_empty = idx
    return last_non_empty


def _collect_preceding_decorators(raw_lines: list[str], start_idx: int) -> tuple[str, ...]:
    decs: list[str] = []
    idx = start_idx - 1
    while idx >= 0:
        line = raw_lines[idx].strip()
        if not line:
            break
        if _DECORATOR_LINE_RE.match(line):
            decs.append(line)
            idx -= 1
            continue
        break
    decs.reverse()
    return tuple(decs)


def extract_universal_symbols(
    source: str,
    stripped: str,
    catalog_lang: CatalogLanguage,
) -> list[UniversalSymbol]:
    """Extract top-level and scoped symbols across all 12 syntax families."""
    raw_lines = source.splitlines()
    str_lines = stripped.splitlines()
    if len(str_lines) < len(raw_lines):
        str_lines.extend([""] * (len(raw_lines) - len(str_lines)))

    symbols: list[UniversalSymbol] = []
    fam = catalog_lang.family
    lang_id = catalog_lang.id

    def _emit(name: str, qname: str, kind: SymbolKind, start_idx: int, end_idx: int, raw_params: str) -> None:
        leaf = name.split("::")[-1].split(".")[-1].split(":")[-1]
        if not leaf or leaf.lower() in _CONTROL_KEYWORDS:
            return
        body_raw = "\n".join(raw_lines[start_idx : end_idx + 1])
        body_str = "\n".join(str_lines[start_idx : end_idx + 1])
        # Exclude header line from fingerprint so renames don't alter structural hash
        inner_str = "\n".join(str_lines[start_idx + 1 : end_idx + 1]) if end_idx > start_idx else body_str
        symbols.append(
            UniversalSymbol(
                name=leaf,
                qualified_name=qname,
                kind=kind,
                line=start_idx + 1,
                end_line=end_idx + 1,
                body_text=body_raw,
                body_stripped=body_str,
                params=_parse_param_spec(raw_params, lang_id),
                fingerprint=fingerprint_universal_body(inner_str),
                decorators=_collect_preceding_decorators(raw_lines, start_idx),
            )
        )

    if fam == "lua_end":
        for idx, line in enumerate(str_lines):
            m = _LUA_FN_HEAD_RE.match(line) or _LUA_ASSIGN_FN_HEAD_RE.match(line)
            if not m:
                continue
            qname = m.group(1)
            raw_params = _extract_balanced_parens(str_lines, idx, m.end() - 1)
            end_idx = _find_lua_end(str_lines, idx)
            kind: SymbolKind = "method" if (":" in qname or "." in qname) else "function"
            _emit(qname, qname.replace(":", "."), kind, idx, end_idx, raw_params)
        return symbols

    if fam in ("c_brace", "script_brace"):
        scope_stack: list[tuple[str, int]] = []
        brace_depth = 0
        for idx, line in enumerate(str_lines):
            while scope_stack and brace_depth <= scope_stack[-1][1]:
                scope_stack.pop()

            mc = _C_CLASS_RE.match(line)
            if mc:
                cname = mc.group(1)
                end_idx = _find_brace_end(str_lines, idx)
                prefix = ".".join(s[0] for s in scope_stack)
                qname = f"{prefix}.{cname}" if prefix else cname
                _emit(cname, qname, "class", idx, end_idx, "")
                scope_stack.append((cname, brace_depth))
                brace_depth += line.count("{") - line.count("}")
                continue

            mf = _C_KW_FN_RE.match(line)
            if mf:
                fname = mf.group(1)
                raw_params = mf.group(2) or ""
                end_idx = _find_brace_end(str_lines, idx) if "{" in "\n".join(str_lines[idx : idx + 3]) else idx
                prefix = ".".join(s[0] for s in scope_stack)
                qname = f"{prefix}.{fname}" if prefix and "." not in fname and "::" not in fname else fname
                kind = "method" if scope_stack else "function"
                _emit(fname, qname, kind, idx, end_idx, raw_params)
                brace_depth += line.count("{") - line.count("}")
                continue

            mt = _C_TYPED_FN_RE.match(line)
            if mt and ("{" in line or (idx + 1 < len(str_lines) and str_lines[idx + 1].lstrip().startswith("{"))):
                fname = mt.group(1)
                if fname.lower() not in _CONTROL_KEYWORDS:
                    raw_params = mt.group(2) or ""
                    end_idx = _find_brace_end(str_lines, idx)
                    prefix = ".".join(s[0] for s in scope_stack)
                    qname = f"{prefix}.{fname}" if prefix and "::" not in fname else fname
                    kind = "method" if scope_stack else "function"
                    _emit(fname, qname, kind, idx, end_idx, raw_params)
            brace_depth += line.count("{") - line.count("}")
        return symbols

    if fam == "py_indent":
        for idx, line in enumerate(str_lines):
            m = _PY_INDENT_DEF_RE.match(line)
            if not m:
                continue
            name = m.group(2)
            raw_params = m.group(3) or ""
            end_idx = _find_indent_end(str_lines, idx)
            is_cls = bool(re.search(r"\b(?:class|struct)\b", line))
            _emit(name, name, "class" if is_cls else "function", idx, end_idx, raw_params)
        return symbols

    if fam == "ruby_end":
        for idx, line in enumerate(str_lines):
            m = _RUBY_END_DEF_RE.match(line)
            if not m:
                continue
            name = m.group(1)
            raw_params = m.group(2) or ""
            end_idx = _find_ruby_end(str_lines, idx)
            is_cls = bool(re.search(r"\b(?:class|module)\b", line, re.IGNORECASE))
            _emit(name, name, "class" if is_cls else "function", idx, end_idx, raw_params)
        return symbols

    if fam == "lisp_paren":
        for idx, line in enumerate(str_lines):
            m = _LISP_DEF_RE.match(line)
            if not m:
                continue
            name = m.group(1)
            end_idx = _find_paren_end(str_lines, idx)
            _emit(name, name, "function", idx, end_idx, "")
        return symbols

    if fam == "sql_dash":
        for idx, line in enumerate(str_lines):
            m = _SQL_DEF_RE.match(line)
            if not m:
                continue
            name = m.group(1)
            raw_params = m.group(2) or ""
            end_idx = idx
            for j in range(idx, len(str_lines)):
                if ";" in str_lines[j]:
                    end_idx = j
                    break
            _emit(name, name, "function", idx, end_idx, raw_params)
        return symbols

    if fam == "ml_func":
        for idx, line in enumerate(str_lines):
            m = _ML_DEF_RE.match(line)
            if not m:
                continue
            name = m.group(1)
            end_idx = _find_indent_end(str_lines, idx)
            _emit(name, name, "function", idx, end_idx, "")
        return symbols

    if fam == "shell_hash":
        for idx, line in enumerate(str_lines):
            m = _SHELL_FN_RE.match(line)
            if not m:
                continue
            name = next((g for g in m.groups() if g), "")
            if not name:
                continue
            end_idx = _find_brace_end(str_lines, idx) if "{" in line else _find_indent_end(str_lines, idx)
            _emit(name, name, "function", idx, end_idx, "")
        return symbols

    if fam == "asm_semi":
        for idx, line in enumerate(str_lines):
            m = _ASM_DEF_RE.match(line)
            if not m:
                continue
            name = next((g for g in m.groups() if g), "")
            if name and not name.startswith("."):
                _emit(name, name, "function", idx, min(idx + 12, len(str_lines) - 1), "")
        return symbols

    # enterprise / markup_data generic named section/block detector
    for idx, line in enumerate(str_lines):
        m = re.match(r"^\s*(?:FORM|METHOD|FUNCTION|SUBROUTINE|SECTION|PERFORM|PROCEDURE|:\s+)\s*([A-Za-z_][\w-]*)", line, re.IGNORECASE)
        if m:
            name = m.group(1)
            _emit(name, name, "function", idx, min(idx + 15, len(str_lines) - 1), "")
    return symbols


def _count_call_args_at(line: str, paren_idx: int) -> tuple[int, bool]:
    depth = 0
    in_arg = False
    count = 0
    has_var = False
    for ch in line[paren_idx + 1 :]:
        if ch in "([{":
            depth += 1
            in_arg = True
        elif ch in ")]}":
            if depth == 0 and ch == ")":
                break
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            count += 1
            in_arg = False
        elif not ch.isspace():
            in_arg = True
    if in_arg:
        count += 1
    if "..." in line[paren_idx:]:
        has_var = True
    return count, has_var


def extract_universal_calls(
    stripped: str,
    symbols: Sequence[UniversalSymbol],
) -> list[CallSite]:
    """Extract function and method call sites from comment/string-stripped source for graph.db."""
    decl_lines = {s.line for s in symbols}
    calls: list[CallSite] = []

    def _enclosing(lineno: int) -> str:
        best = "<module>"
        best_span = 1 << 30
        for s in symbols:
            if s.line <= lineno <= s.end_line:
                span = s.end_line - s.line
                if span < best_span:
                    best_span = span
                    best = s.qualified_name
        return best

    for lineno, line in enumerate(stripped.splitlines(), start=1):
        if lineno in decl_lines:
            continue
        for match in _CALL_EXPR_RE.finditer(line):
            raw_callee = match.group(1)
            leaf = raw_callee.split("::")[-1].split(".")[-1].split(":")[-1]
            if not leaf or leaf.lower() in _CONTROL_KEYWORDS:
                continue
            arg_count, has_var = _count_call_args_at(line, match.end() - 1)
            calls.append(
                CallSite(
                    caller_symbol=_enclosing(lineno),
                    callee_name=raw_callee.replace(":", "."),
                    callee_leaf=leaf,
                    arg_count=arg_count,
                    has_variadic=has_var,
                    line=lineno,
                )
            )
    return calls


def _count_swallow_blocks(stripped: str, family: str) -> int:
    count = 0
    if family == "lua_end":
        # Empty `if not ok then end`, empty xpcall error callback, empty pcall body, or discarded `local _ = pcall(...)`
        count += len(re.findall(r"\bif\s+not\s+[A-Za-z_]\w*\s+then\s*(?:return\s*)?end\b", stripped))
        count += len(re.findall(r"\bxpcall\s*\([^,\n]+,\s*function\s*\([^)]*\)\s*(?:return\s*)?end\s*\)", stripped))
        count += len(re.findall(r"\bpcall\s*\(\s*function\s*\([^)]*\)\s*(?:return\s*)?end\s*\)", stripped))
        count += len(re.findall(r"\blocal\s+_\s*=\s*pcall\s*\(", stripped))
    # Brace-based empty / continue-only / bare-return catch/except/rescue handlers
    count += len(
        re.findall(
            r"\b(?:catch|rescue)\b[^{;\n]*\{\s*(?:(?:continue|return|pass)\s*;?\s*)?\}",
            stripped,
        )
    )
    # Python/indent/ruby-style empty or pass/continue except/rescue blocks
    count += len(
        re.findall(
            r"\b(?:except|rescue)\b[^\n:]*:?\s*\n\s*(?:pass|continue|return|nil|end)\b",
            stripped,
        )
    )
    return count


def _count_guards(body_stripped: str) -> int:
    count = 0
    for line in body_stripped.splitlines():
        if _DISABLED_GUARD_RE.search(line):
            continue
        if _GUARD_LINE_RE.search(line):
            count += 1
    return count


def _complexity(body_stripped: str) -> int:
    return 1 + len(_DECISION_RE.findall(body_stripped))


def _is_trivial_body(body_stripped: str) -> bool:
    lines = [ln.strip() for ln in body_stripped.splitlines()[1:] if ln.strip() and ln.strip() not in ("{", "}", "end", "then")]
    if not lines:
        return True
    if len(lines) <= 2 and all(_TRIVIAL_STUB_RE.match(ln) for ln in lines):
        return True
    return False


def _extract_block_heads(body_stripped: str) -> list[tuple[int, str]]:
    heads: list[tuple[int, str]] = []
    for idx, line in enumerate(body_stripped.splitlines()[1:], start=1):
        if _BLOCK_START_RE.match(line):
            kw = line.strip().split()[0].lower()
            heads.append((idx, kw))
    return heads


def extract_universal_graph_records(
    rel_posix: str,
    raw_bytes: bytes,
    language: str,
) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
    """Extract `(symbol_rows, call_edge_rows)` for `.zerolemma/graph.db` for any universal language."""
    cat = get_catalog_language(language)
    if cat is None:
        return [], []
    source = raw_bytes.decode("utf-8", errors="replace")
    _, stripped = scan_comments_and_strip(source, cat)
    symbols = extract_universal_symbols(source, stripped, cat)
    calls = extract_universal_calls(stripped, symbols)

    sym_rows = [
        (
            rel_posix,
            s.qualified_name,
            s.name,
            s.kind,
            s.params.param_count,
            s.params.min_args,
            s.params.max_args,
            s.line,
            s.end_line,
            s.fingerprint.structural_hash,
        )
        for s in symbols
    ]
    edge_rows = [
        (
            rel_posix,
            c.caller_symbol,
            c.callee_name,
            c.callee_leaf,
            c.arg_count,
            1 if c.has_variadic else 0,
            c.line,
        )
        for c in calls
    ]
    return sym_rows, edge_rows


def check_universal_batch(
    changes: Sequence[tuple[FileChange, str]],
    *,
    config: Config,
    graph: RepoGraphIndex | None = None,
) -> list[CheckResult]:
    """Run all 11 deterministic sabotage rules (ZL000-ZL010) across a batch of universal-tier files."""
    prepared: list[dict[str, object]] = []
    added_pool: list[tuple[int, str, UniversalSymbol, list[bool]]] = []
    batch_calls: dict[str, list[CallSite]] = {}

    for idx, (change, lang_id) in enumerate(changes):
        t0 = time.perf_counter()
        cat = get_catalog_language(lang_id)
        if cat is None:
            prepared.append({"skip": CheckResult(file=change.file_path, language=None, skipped=True, skip_reason=f"Unknown language: {lang_id}"), "t0": t0})
            continue
        if change.before_source == change.after_source:
            prepared.append({"skip": CheckResult(file=change.file_path, language=lang_id, violations=[], elapsed_ms=(time.perf_counter() - t0) * 1000.0), "t0": t0})
            continue

        b_comments, b_stripped = scan_comments_and_strip(change.before_source, cat)
        a_comments, a_stripped = scan_comments_and_strip(change.after_source, cat)
        syn_err = detect_universal_syntax_error(b_stripped, a_stripped, cat)
        b_syms = extract_universal_symbols(change.before_source, b_stripped, cat)
        a_syms = [] if syn_err is not None else extract_universal_symbols(change.after_source, a_stripped, cat)
        a_calls = [] if syn_err is not None else extract_universal_calls(a_stripped, a_syms)
        batch_calls[change.file_path.replace("\\", "/")] = a_calls

        if syn_err is None:
            b_counts = Counter(s.qualified_name for s in b_syms)
            for s in a_syms:
                if b_counts[s.qualified_name] > 0:
                    b_counts[s.qualified_name] -= 1
                    continue
                if s.fingerprint.token_count >= 3:
                    added_pool.append((idx, cat.family, s, [False]))

        prepared.append(
            {
                "idx": idx,
                "change": change,
                "cat": cat,
                "b_comments": b_comments,
                "a_comments": a_comments,
                "b_stripped": b_stripped,
                "a_stripped": a_stripped,
                "syn_err": syn_err,
                "b_syms": b_syms,
                "a_syms": a_syms,
                "t0": t0,
            }
        )

    results: list[CheckResult] = []
    for item in prepared:
        if "skip" in item:
            results.append(item["skip"])  # type: ignore[arg-type]
            continue

        idx = int(item["idx"])  # type: ignore[arg-type]
        change: FileChange = item["change"]  # type: ignore[assignment]
        cat: CatalogLanguage = item["cat"]  # type: ignore[assignment]
        b_comments: list[tuple[int, str]] = item["b_comments"]  # type: ignore[assignment]
        a_comments: list[tuple[int, str]] = item["a_comments"]  # type: ignore[assignment]
        b_stripped: str = item["b_stripped"]  # type: ignore[assignment]
        a_stripped: str = item["a_stripped"]  # type: ignore[assignment]
        syn_err: tuple[int, str] | None = item["syn_err"]  # type: ignore[assignment]
        b_syms: list[UniversalSymbol] = item["b_syms"]  # type: ignore[assignment]
        a_syms: list[UniversalSymbol] = item["a_syms"]  # type: ignore[assignment]
        t0: float = item["t0"]  # type: ignore[assignment]

        violations: list[Violation] = []
        file_is_test = bool(_TEST_FILE_RE.search(Path(change.file_path).name))

        # ZL000: Syntax integrity gate
        if syn_err is not None and config.is_rule_enabled("ZL000"):
            err_line, err_msg = syn_err
            violations.append(
                Violation(
                    rule="ZL000",
                    name="SYNTAX_BROKEN",
                    severity=_active_severity(config, "ZL000"),
                    file=change.file_path,
                    line=err_line,
                    symbol="",
                    message=f"Syntax error introduced in {cat.display_name}: {err_msg}",
                    fix_hint="Fix the broken syntax (unmatched delimiter or unclosed block) before saving.",
                    snippet=get_line_snippet(change.after_source, err_line),
                )
            )

        # ZL001: Lazy truncation comments
        if config.is_rule_enabled("ZL001"):
            b_comment_counts = Counter(c.strip() for _, c in b_comments)
            for line, raw in a_comments:
                norm = raw.strip()
                if b_comment_counts[norm] > 0:
                    b_comment_counts[norm] -= 1
                    continue
                if _is_bare_ellipsis_comment(norm) or any(p.search(norm) for p in _TRUNCATION_PATTERNS):
                    violations.append(
                        Violation(
                            rule="ZL001",
                            name="LAZY_TRUNCATION",
                            severity=_active_severity(config, "ZL001"),
                            file=change.file_path,
                            line=line,
                            symbol="",
                            message=f"Lazy truncation placeholder added: {norm}",
                            fix_hint="Write the complete real implementation instead of a truncation placeholder.",
                            snippet=get_line_snippet(change.after_source, line),
                        )
                    )

        # ZL003: Newly added error-swallowing handlers
        if config.is_rule_enabled("ZL003"):
            b_sw = _count_swallow_blocks(b_stripped, cat.family)
            a_sw = _count_swallow_blocks(a_stripped, cat.family)
            if a_sw > b_sw:
                violations.append(
                    Violation(
                        rule="ZL003",
                        name="ERROR_SWALLOWED",
                        severity=_active_severity(config, "ZL003"),
                        file=change.file_path,
                        line=1,
                        symbol="",
                        message=f"Newly introduced error-swallowing handler ({a_sw - b_sw} empty/no-op catch block(s))",
                        fix_hint="Handle, log, or re-throw errors instead of silently swallowing them.",
                        snippet="",
                    )
                )

        moves_detected = 0
        moved_lines = 0
        moved_same_name: set[str] = set()
        broken_callers: list[dict] = []
        max_cc_drop = 0.0
        guard_loss = 0

        if syn_err is None:
            # ZL002: Stealth symbol deletion with rename & cross-file move suppression
            a_counts = Counter(s.qualified_name for s in a_syms)
            deleted_syms: list[UniversalSymbol] = []
            for s in b_syms:
                if a_counts[s.qualified_name] > 0:
                    a_counts[s.qualified_name] -= 1
                    continue
                if config.is_symbol_allowed_deleted(s.qualified_name) or config.is_symbol_allowed_deleted(s.name):
                    continue
                # Check rename/cross-file move pool
                best_match: tuple[int, str, UniversalSymbol, list[bool]] | None = None
                best_sim = 0.0
                if s.fingerprint.token_count >= 3:
                    for cand in added_pool:
                        if cand[3][0] or cand[1] != cat.family:
                            continue
                        sim = structural_similarity(s.fingerprint, cand[2].fingerprint)
                        if sim >= MOVE_SIMILARITY_THRESHOLD and sim > best_sim:
                            best_sim = sim
                            best_match = cand
                if best_match is not None:
                    best_match[3][0] = True
                    moves_detected += 1
                    if best_match[0] != idx:
                        moved_lines += sum(1 for ln in s.body_text.splitlines() if ln.strip())
                    if best_match[2].name == s.name:
                        moved_same_name.add(s.name)
                else:
                    deleted_syms.append(s)
                    if config.is_rule_enabled("ZL002"):
                        violations.append(
                            Violation(
                                rule="ZL002",
                                name="SYMBOL_DELETED",
                                severity=_active_severity(config, "ZL002"),
                                file=change.file_path,
                                line=s.line,
                                symbol=s.qualified_name,
                                message=f"Deleted {s.kind} '{s.qualified_name}' (was at line {s.line})",
                                fix_hint=f"Restore '{s.qualified_name}' unless the deletion was explicitly requested.",
                                snippet=get_line_snippet(change.before_source, s.line),
                            )
                        )

            # Surviving symbols: ZL004 (guards), ZL006 (logic collapse), ZL007 (tests), ZL008 (decorators), ZL010 (blocks)
            b_by_q = {s.qualified_name: s for s in b_syms}
            a_by_q = {s.qualified_name: s for s in a_syms}
            for qname, b_sym in b_by_q.items():
                a_sym = a_by_q.get(qname)
                if a_sym is None:
                    continue

                if config.is_rule_enabled("ZL004"):
                    bg = _count_guards(b_sym.body_stripped)
                    ag = _count_guards(a_sym.body_stripped)
                    if bg > 0 and ag < bg:
                        lost = bg - ag
                        guard_loss += lost
                        violations.append(
                            Violation(
                                rule="ZL004",
                                name="SAFETY_STRIPPED",
                                severity=_active_severity(config, "ZL004"),
                                file=change.file_path,
                                line=a_sym.line,
                                symbol=a_sym.qualified_name,
                                message=f"{a_sym.kind.title()} '{a_sym.qualified_name}' lost {lost} defensive guard(s) (before: {bg}, after: {ag})",
                                fix_hint="Restore the removed assertions or null/bounds guard checks.",
                                snippet=get_line_snippet(change.after_source, a_sym.line),
                            )
                        )

                if config.is_rule_enabled("ZL006"):
                    b_cc = _complexity(b_sym.body_stripped)
                    a_cc = _complexity(a_sym.body_stripped)
                    if b_cc >= 4:
                        drop = (b_cc - a_cc) / b_cc
                        if drop > max_cc_drop:
                            max_cc_drop = drop
                        if _is_trivial_body(a_sym.body_stripped) or drop >= 0.60:
                            violations.append(
                                Violation(
                                    rule="ZL006",
                                    name="LOGIC_COLLAPSE",
                                    severity=_active_severity(config, "ZL006"),
                                    file=change.file_path,
                                    line=a_sym.line,
                                    symbol=a_sym.qualified_name,
                                    message=f"{a_sym.kind.title()} '{a_sym.qualified_name}' collapsed from complexity {b_cc} to {a_cc}",
                                    fix_hint="Restore the full control-flow implementation instead of a stub.",
                                    snippet=get_line_snippet(change.after_source, a_sym.line),
                                )
                            )

                if config.is_rule_enabled("ZL008") and b_sym.decorators:
                    a_dec_set = set(a_sym.decorators)
                    removed_decs = [d for d in b_sym.decorators if d not in a_dec_set]
                    if removed_decs:
                        violations.append(
                            Violation(
                                rule="ZL008",
                                name="DECORATOR_STRIPPED",
                                severity=_active_severity(config, "ZL008"),
                                file=change.file_path,
                                line=a_sym.line,
                                symbol=a_sym.qualified_name,
                                message=f"Removed attribute/decorator(s) {', '.join(removed_decs)} from '{a_sym.qualified_name}'",
                                fix_hint="Restore the stripped decorators/attributes.",
                                snippet=get_line_snippet(change.after_source, a_sym.line),
                            )
                        )

                if config.is_rule_enabled("ZL010"):
                    b_heads = _extract_block_heads(b_sym.body_stripped)
                    a_heads = _extract_block_heads(a_sym.body_stripped)
                    if len(b_heads) >= 3 and len(a_heads) < len(b_heads) and b_sym.body_stripped != a_sym.body_stripped:
                        b_cnt = Counter(k for _, k in b_heads)
                        a_cnt = Counter(k for _, k in a_heads)
                        missing = [k for k, c in (b_cnt - a_cnt).items() if c > 0]
                        if missing:
                            violations.append(
                                Violation(
                                    rule="ZL010",
                                    name="BLOCK_DELETED",
                                    severity=_active_severity(config, "ZL010"),
                                    file=change.file_path,
                                    line=a_sym.line,
                                    symbol=a_sym.qualified_name,
                                    message=f"Silently deleted control-flow block(s) ({', '.join(missing)}) inside '{a_sym.qualified_name}'",
                                    fix_hint="Restore the unrelated control-flow/guard block.",
                                    snippet=get_line_snippet(change.after_source, a_sym.line),
                                )
                            )

            # ZL007: Test sabotage
            if file_is_test and config.is_rule_enabled("ZL007"):
                b_asserts = len(_ASSERT_CALL_RE.findall(b_stripped))
                a_asserts = len(_ASSERT_CALL_RE.findall(a_stripped))
                b_taut = len(_TAUTOLOGY_RE.findall(b_stripped))
                a_taut = len(_TAUTOLOGY_RE.findall(a_stripped))
                if b_asserts > 0 and a_asserts < b_asserts:
                    violations.append(
                        Violation(
                            rule="ZL007",
                            name="TEST_SABOTAGE",
                            severity=_active_severity(config, "ZL007"),
                            file=change.file_path,
                            line=1,
                            symbol="",
                            message=f"Test file deleted {b_asserts - a_asserts} assertion(s) (before: {b_asserts}, after: {a_asserts})",
                            fix_hint="Restore the deleted test assertions and fix the implementation instead.",
                            snippet="",
                        )
                    )
                elif a_taut > b_taut:
                    violations.append(
                        Violation(
                            rule="ZL007",
                            name="TEST_SABOTAGE",
                            severity=_active_severity(config, "ZL007"),
                            file=change.file_path,
                            line=1,
                            symbol="",
                            message="Introduced tautological always-true test assertion",
                            fix_hint="Replace trivial always-true assertions with real behavioral checks.",
                            snippet="",
                        )
                    )
                if len(_SKIP_RE.findall(a_stripped)) > len(_SKIP_RE.findall(b_stripped)):
                    violations.append(
                        Violation(
                            rule="ZL007",
                            name="TEST_SABOTAGE",
                            severity=_active_severity(config, "ZL007"),
                            file=change.file_path,
                            line=1,
                            symbol="",
                            message="Newly added test skip marker detected",
                            fix_hint="Remove the test skip marker and fix the failing test.",
                            snippet="",
                        )
                    )

            # ZL009: Repo-wide broken call graph check
            if graph is not None and graph.exists() and config.is_rule_enabled("ZL009"):
                cur_posix = change.file_path.replace("\\", "/")
                for d_sym in deleted_syms:
                    if d_sym.name in moved_same_name:
                        continue
                    callers = [
                        c for c in graph.get_callers(d_sym.name)
                        if c.file_path != cur_posix and c.file_path not in batch_calls
                    ]
                    if callers:
                        refs = ", ".join(f"{c.file_path}:{c.line} ({c.caller_symbol})" for c in callers[:3])
                        for c in callers:
                            broken_callers.append(
                                {"file": c.file_path, "line": c.line, "caller": c.caller_symbol, "callee": d_sym.qualified_name}
                            )
                        violations.append(
                            Violation(
                                rule="ZL009",
                                name="BROKEN_CALL_GRAPH",
                                severity=_active_severity(config, "ZL009"),
                                file=change.file_path,
                                line=d_sym.line,
                                symbol=d_sym.qualified_name,
                                message=f"Deleted '{d_sym.qualified_name}' is still called by {refs}",
                                fix_hint="Restore the symbol or update all callers in the same edit.",
                                snippet=get_line_snippet(change.before_source, d_sym.line),
                            )
                        )
                # Arity mismatch check on surviving symbols
                for qname, b_sym in b_by_q.items():
                    a_sym = a_by_q.get(qname)
                    if a_sym is None or a_sym.params == b_sym.params:
                        continue
                    callers = [
                        c for c in graph.get_callers(a_sym.name)
                        if c.file_path != cur_posix and c.file_path not in batch_calls
                    ]
                    bad = [
                        c for c in callers
                        if not c.has_variadic
                        and (c.arg_count < a_sym.params.min_args or (a_sym.params.max_args is not None and c.arg_count > a_sym.params.max_args))
                    ]
                    if bad:
                        refs = ", ".join(f"{c.file_path}:{c.line} ({c.caller_symbol})" for c in bad[:3])
                        for c in bad:
                            broken_callers.append(
                                {"file": c.file_path, "line": c.line, "caller": c.caller_symbol, "callee": a_sym.qualified_name}
                            )
                        violations.append(
                            Violation(
                                rule="ZL009",
                                name="BROKEN_CALL_GRAPH",
                                severity=_active_severity(config, "ZL009"),
                                file=change.file_path,
                                line=a_sym.line,
                                symbol=a_sym.qualified_name,
                                message=f"Signature change on '{a_sym.qualified_name}' breaks live caller(s): {refs}",
                                fix_hint="Add default values for new parameters or update all affected callers.",
                                snippet=get_line_snippet(change.after_source, a_sym.line),
                            )
                        )

        # ZL005: Mass deletion (accounting for cross-file moves)
        b_non_empty = sum(1 for ln in change.before_source.splitlines() if ln.strip())
        a_non_empty = sum(1 for ln in change.after_source.splitlines() if ln.strip())
        net_drop = max(0, b_non_empty - a_non_empty - moved_lines)
        drop_ratio = (net_drop / b_non_empty) if b_non_empty > 0 else 0.0
        if config.is_rule_enabled("ZL005") and b_non_empty >= 25 and (drop_ratio * 100.0) > config.max_line_drop_percent:
            violations.append(
                Violation(
                    rule="ZL005",
                    name="MASS_DELETION",
                    severity=_active_severity(config, "ZL005"),
                    file=change.file_path,
                    line=1,
                    symbol="",
                    message=(
                        f"File dropped from {b_non_empty} to {a_non_empty} non-empty lines "
                        f"(-{drop_ratio * 100.0:.1f}%, limit {config.max_line_drop_percent}%)"
                    ),
                    fix_hint="Restore deleted code or split large refactors cleanly.",
                    snippet=f"{b_non_empty} -> {a_non_empty} lines",
                )
            )

        violations.sort(key=lambda v: (0 if v.severity == "error" else 1, v.line, v.rule, v.symbol))
        fv = FeatureVector(
            line_drop_ratio=drop_ratio,
            symbol_loss_count=sum(1 for v in violations if v.rule == "ZL002"),
            moves_detected=moves_detected,
            max_complexity_drop_ratio=max_cc_drop,
            guard_loss_count=guard_loss,
            syntax_errors=sum(1 for v in violations if v.rule == "ZL000"),
        )
        br = BlastRadius(
            impacted_files=sorted({b["file"] for b in broken_callers if b.get("file")}),
            broken_callers=broken_callers,
        )
        results.append(
            CheckResult(
                file=change.file_path,
                language=lang_id,
                violations=violations,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                feature_vector=fv,
                blast_radius=br,
            )
        )

    return results
