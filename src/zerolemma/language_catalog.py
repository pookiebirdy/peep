# language_catalog.py — Python 3.11+, ZeroLemma Gate. 250-language catalog with syntax families, extensions, and aliases.

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

SyntaxFamily = Literal[
    "c_brace",
    "lua_end",
    "ruby_end",
    "py_indent",
    "script_brace",
    "ml_func",
    "lisp_paren",
    "asm_semi",
    "sql_dash",
    "shell_hash",
    "enterprise",
    "markup_data",
]


@dataclass(frozen=True, slots=True)
class CatalogLanguage:
    """Metadata and syntax family descriptor for one of ZeroLemma's 250 supported languages."""

    id: str
    display_name: str
    family: SyntaxFamily
    extensions: tuple[str, ...]
    line_comments: tuple[str, ...]
    block_comments: tuple[tuple[str, str], ...] = ()
    filenames: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    auto_watch: bool = True
    native_ts_target: str | None = None


# Default comment specs per syntax family (overridable per language)
_FAMILY_COMMENTS: dict[SyntaxFamily, tuple[tuple[str, ...], tuple[tuple[str, str], ...]]] = {
    "c_brace": (("//",), (("/*", "*/"),)),
    "lua_end": (("--",), (("--[[", "]]"),)),
    "ruby_end": (("#",), ()),
    "py_indent": (("#",), ()),
    "script_brace": (("//", "#"), (("/*", "*/"),)),
    "ml_func": (("--", "//"), (("{-", "-}"), ("(*", "*)"))),
    "lisp_paren": ((";",), (("#|", "|#"),)),
    "asm_semi": ((";", "//", "#"), (("/*", "*/"),)),
    "sql_dash": (("--",), (("/*", "*/"),)),
    "shell_hash": (("#",), ()),
    "enterprise": (("*", "//", "--", "#"), (("/*", "*/"),)),
    "markup_data": (("#", "//", "--"), (("<!--", "-->"), ("/*", "*/"))),
}


def _lang(
    lang_id: str,
    display_name: str,
    family: SyntaxFamily,
    exts: tuple[str, ...],
    *,
    lc: tuple[str, ...] | None = None,
    bc: tuple[tuple[str, str], ...] | None = None,
    filenames: tuple[str, ...] = (),
    aliases: tuple[str, ...] = (),
    auto_watch: bool = True,
    native_ts_target: str | None = None,
) -> CatalogLanguage:
    def_lc, def_bc = _FAMILY_COMMENTS[family]
    return CatalogLanguage(
        id=lang_id,
        display_name=display_name,
        family=family,
        extensions=exts,
        line_comments=def_lc if lc is None else lc,
        block_comments=def_bc if bc is None else bc,
        filenames=filenames,
        aliases=aliases,
        auto_watch=auto_watch,
        native_ts_target=native_ts_target,
    )


# Exactly 250 famous programming, scripting, game-dev, shader, HDL, assembly, query, build, and DSL languages.
_RAW_CATALOG: tuple[CatalogLanguage, ...] = (
    # --- Core Native Tree-sitter & Flagship Systems/App Languages (1-25) ---
    _lang("python", "Python", "py_indent", (".py", ".pyi", ".pyw"), aliases=("py", "python3"), native_ts_target="python"),
    _lang("javascript", "JavaScript", "c_brace", (".js", ".mjs", ".cjs", ".jsx"), aliases=("js", "ecmascript", "node"), native_ts_target="javascript"),
    _lang("typescript", "TypeScript", "c_brace", (".ts", ".mts", ".cts"), aliases=("ts",), native_ts_target="typescript"),
    _lang("tsx", "TSX (TypeScript React)", "c_brace", (".tsx",), aliases=("typescriptreact",), native_ts_target="tsx"),
    _lang("c", "C", "c_brace", (".c", ".h"), aliases=("ansi-c", "c99", "c11", "c23"), native_ts_target="cpp"),
    _lang("cpp", "C++", "c_brace", (".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx", ".ixx", ".cppm"), aliases=("c++", "c+", "cxx", "cplusplus"), native_ts_target="cpp"),
    _lang("csharp", "C#", "c_brace", (".cs", ".csx"), aliases=("c#", "cs", "dotnet"), native_ts_target="csharp"),
    _lang("go", "Go", "c_brace", (".go",), aliases=("golang",), native_ts_target="go"),
    _lang("rust", "Rust", "c_brace", (".rs",), aliases=("rs",), native_ts_target="rust"),
    _lang("luau", "Luau (Roblox)", "lua_end", (".luau", ".rbxlx", ".rbxmx"), aliases=("roblox-lua", "rbxlua", "roblox", "roblox-xml")),
    _lang("lua", "Lua", "lua_end", (".lua",), aliases=("luajit",)),
    _lang("java", "Java", "c_brace", (".java",)),
    _lang("kotlin", "Kotlin", "c_brace", (".kt", ".kts"), aliases=("kt",)),
    _lang("swift", "Swift", "c_brace", (".swift",)),
    _lang("objc", "Objective-C", "c_brace", (".m",), aliases=("objective-c", "objectivec")),
    _lang("objcpp", "Objective-C++", "c_brace", (".mm",), aliases=("objective-c++",)),
    _lang("zig", "Zig", "c_brace", (".zig",)),
    _lang("odin", "Odin", "c_brace", (".odin",)),
    _lang("vlang", "V", "c_brace", (".v",), aliases=("v-lang",)),
    _lang("nim", "Nim", "py_indent", (".nim", ".nims")),
    _lang("dlang", "D", "c_brace", (".d",), aliases=("d-lang",)),
    _lang("dart", "Dart", "c_brace", (".dart",)),
    _lang("scala", "Scala", "c_brace", (".scala", ".sc")),
    _lang("groovy", "Groovy", "c_brace", (".groovy", ".gvy", ".gradle")),
    _lang("mojo", "Mojo", "py_indent", (".mojo", ".🔥")),
    # --- Web, Scripting & Dynamic Languages (26-60) ---
    _lang("ruby", "Ruby", "ruby_end", (".rb", ".rake", ".gemspec"), filenames=("Rakefile", "Gemfile"), aliases=("rb",)),
    _lang("php", "PHP", "script_brace", (".php", ".phtml", ".php8")),
    _lang("hack", "Hack", "script_brace", (".hack", ".hhi")),
    _lang("perl", "Perl", "script_brace", (".pl", ".pm", ".t"), lc=("#",), bc=()),
    _lang("raku", "Raku (Perl 6)", "script_brace", (".raku", ".rakumod", ".p6"), lc=("#",), bc=(), aliases=("perl6",)),
    _lang("crystal", "Crystal", "ruby_end", (".cr",)),
    _lang("elixir", "Elixir", "ruby_end", (".ex", ".exs")),
    _lang("erlang", "Erlang", "ml_func", (".erl", ".hrl"), lc=("%",), bc=()),
    _lang("gleam", "Gleam", "c_brace", (".gleam",)),
    _lang("julia", "Julia", "ruby_end", (".jl",), lc=("#",), bc=(("#=", "=#"),)),
    _lang("r", "R", "script_brace", (".r", ".R"), lc=("#",), bc=(), aliases=("rlang",)),
    _lang("matlab", "MATLAB", "ruby_end", (".matlab",), lc=("%",), bc=(("%{", "%}"),)),
    _lang("octave", "GNU Octave", "ruby_end", (".oct",), lc=("%", "#"), bc=(("%{", "%}"),)),
    _lang("coffeescript", "CoffeeScript", "py_indent", (".coffee",)),
    _lang("livescript", "LiveScript", "py_indent", (".ls",)),
    _lang("purescript", "PureScript", "ml_func", (".purs",)),
    _lang("elm", "Elm", "ml_func", (".elm",)),
    _lang("rescript", "ReScript", "c_brace", (".res", ".resi")),
    _lang("reasonml", "ReasonML", "c_brace", (".re", ".rei")),
    _lang("svelte", "Svelte", "script_brace", (".svelte",)),
    _lang("vue", "Vue SFC", "script_brace", (".vue",)),
    _lang("astro", "Astro", "script_brace", (".astro",)),
    _lang("cython", "Cython", "py_indent", (".pyx", ".pxd", ".pxi")),
    _lang("starlark", "Starlark (Bazel)", "py_indent", (".bzl", ".star"), filenames=("BUILD", "WORKSPACE", "BUILD.bazel")),
    _lang("teal", "Teal (Typed Lua)", "lua_end", (".tl",)),
    _lang("moonscript", "MoonScript", "py_indent", (".moon",), lc=("--",)),
    _lang("wren", "Wren", "c_brace", (".wren",)),
    _lang("haxe", "Haxe", "c_brace", (".hx",)),
    _lang("actionscript", "ActionScript 3", "c_brace", (".as",)),
    _lang("tcl", "Tcl", "script_brace", (".tcl",), lc=("#",), bc=()),
    _lang("awk", "AWK", "script_brace", (".awk",), lc=("#",), bc=()),
    _lang("sed", "sed", "shell_hash", (".sed",)),
    _lang("jq", "jq", "shell_hash", (".jq",)),
    _lang("nushell", "Nushell", "shell_hash", (".nu",)),
    _lang("elvish", "Elvish", "shell_hash", (".elv",)),
    # --- Game Dev, Modding & Engine Scripting Languages (61-90) ---
    _lang("gdscript", "GDScript (Godot)", "py_indent", (".gd",)),
    _lang("gml", "GameMaker Language (GML)", "c_brace", (".gml",)),
    _lang("angelscript", "AngelScript", "c_brace", (".angelscript",)),
    _lang("squirrel", "Squirrel", "c_brace", (".nut",)),
    _lang("pawn", "Pawn (SA-MP/AMX)", "c_brace", (".pwn", ".inc")),
    _lang("sqf", "SQF (Arma)", "c_brace", (".sqf",)),
    _lang("papyrus", "Papyrus (Skyrim/Fallout)", "ruby_end", (".psc",), lc=(";",), bc=(("{", "}"),)),
    _lang("unrealscript", "UnrealScript", "c_brace", (".uc",)),
    _lang("verse", "Verse (UEFN)", "py_indent", (".verse",), lc=("#",), bc=(("<#", "#>"),)),
    _lang("jass", "JASS (Warcraft III)", "ruby_end", (".j", ".vj"), lc=("//",)),
    _lang("zscript", "ZScript (GZDoom)", "c_brace", (".zs", ".zsc")),
    _lang("acs", "ACS (Doom)", "c_brace", (".acs",)),
    _lang("dm", "Dream Maker (BYOND)", "py_indent", (".dm",), lc=("//",), bc=(("/*", "*/"),)),
    _lang("lsl", "Linden Scripting Language", "c_brace", (".lsl",)),
    _lang("skript", "Skript (Minecraft)", "py_indent", (".sk",)),
    _lang("mcfunction", "Minecraft Function", "shell_hash", (".mcfunction",)),
    _lang("renpy", "Ren'Py", "py_indent", (".rpy",)),
    _lang("ink", "Ink Narrative Script", "c_brace", (".ink",)),
    _lang("twine", "Twine / Twee", "markup_data", (".twee", ".tw")),
    _lang("yarnspinner", "Yarn Spinner", "c_brace", (".yarn",)),
    _lang("torque", "TorqueScript", "c_brace", (".tscript",)),
    _lang("zen", "ZenScript (CraftTweaker)", "c_brace", (".zsx",)),
    _lang("blitzmax", "BlitzMax", "ruby_end", (".bmx",), lc=("'",)),
    _lang("gmlshader", "Godot Shader (GDShader)", "c_brace", (".gdshader",)),
    _lang("unityshader", "Unity ShaderLab", "c_brace", (".shader", ".cginc", ".compute")),
    _lang("processing", "Processing", "c_brace", (".pde",)),
    _lang("arduino", "Arduino C++", "c_brace", (".ino",)),
    _lang("p5js", "OpenSCAD", "c_brace", (".scad",)),
    _lang("chuck", "ChucK Audio", "c_brace", (".ck",)),
    _lang("supercollider", "SuperCollider", "c_brace", (".scd",)),
    # --- GPU Shaders, Compute & Hardware Description Languages (91-112) ---
    _lang("glsl", "GLSL", "c_brace", (".glsl", ".vert", ".frag", ".geom", ".tesc", ".tese", ".comp")),
    _lang("hlsl", "HLSL (DirectX)", "c_brace", (".hlsl", ".hlsli", ".fx", ".fxh")),
    _lang("wgsl", "WGSL (WebGPU)", "c_brace", (".wgsl",)),
    _lang("metal", "Metal Shading Language", "c_brace", (".metal",)),
    _lang("cuda", "CUDA C++", "c_brace", (".cu", ".cuh")),
    _lang("opencl", "OpenCL C", "c_brace", (".cl",)),
    _lang("slang", "Slang Shader", "c_brace", (".slang",)),
    _lang("ispc", "Intel ISPC", "c_brace", (".ispc",)),
    _lang("osl", "Open Shading Language", "c_brace", (".osl",)),
    _lang("verilog", "Verilog", "ruby_end", (".vlog",), lc=("//",), bc=(("/*", "*/"),)),
    _lang("systemverilog", "SystemVerilog", "ruby_end", (".sv", ".svh"), lc=("//",), bc=(("/*", "*/"),)),
    _lang("vhdl", "VHDL", "ruby_end", (".vhd", ".vhdl"), lc=("--",)),
    _lang("chisel", "Chisel HDL", "c_brace", (".chisel",)),
    _lang("bluespec", "Bluespec SystemVerilog", "ruby_end", (".bsv",), lc=("//",), bc=(("/*", "*/"),)),
    _lang("spinalhdl", "SpinalHDL", "c_brace", (".spinal",)),
    _lang("spice", "SPICE Netlist", "enterprise", (".cir", ".sp"), lc=("*", ";")),
    _lang("modelica", "Modelica", "ruby_end", (".mo",), lc=("//",), bc=(("/*", "*/"),)),
    _lang("systemc", "SystemC", "c_brace", (".scpp",)),
    _lang("triton", "Triton GPU", "py_indent", (".triton",)),
    _lang("futhark", "Futhark", "ml_func", (".fut",), lc=("--",)),
    _lang("bend", "Bend (HVM)", "py_indent", (".bend",)),
    _lang("halide", "Halide", "c_brace", (".halide",)),
    # --- Functional, Logic & Proof Assistant Languages (113-150) ---
    _lang("haskell", "Haskell", "ml_func", (".hs", ".lhs")),
    _lang("ocaml", "OCaml", "ml_func", (".ml", ".mli"), lc=(), bc=(("(*", "*)"),)),
    _lang("fsharp", "F#", "ml_func", (".fs", ".fsi", ".fsx"), lc=("//",), bc=(("(*", "*)"),), aliases=("f#",)),
    _lang("sml", "Standard ML", "ml_func", (".sml",), lc=(), bc=(("(*", "*)"),)),
    _lang("idris", "Idris 2", "ml_func", (".idr", ".lidr")),
    _lang("agda", "Agda", "ml_func", (".agda",)),
    _lang("coq", "Coq / Rocq", "ml_func", (".coq",), lc=(), bc=(("(*", "*)"),)),
    _lang("lean", "Lean 4", "ml_func", (".lean",), lc=("--",), bc=(("/-", "-/"),)),
    _lang("isabelle", "Isabelle/HOL", "ml_func", (".thy",), lc=("--",), bc=(("(*", "*)"),)),
    _lang("dafny", "Dafny", "c_brace", (".dfy",)),
    _lang("tlaplus", "TLA+", "ml_func", (".tla",), lc=("\\*",), bc=(("(*", "*)"),)),
    _lang("alloy", "Alloy", "c_brace", (".als",)),
    _lang("prolog", "Prolog", "ml_func", (".pro", ".prolog"), lc=("%",), bc=(("/*", "*/"),)),
    _lang("datalog", "Datalog", "ml_func", (".dl",), lc=("%", "//")),
    _lang("mercury", "Mercury", "ml_func", (".mercury",), lc=("%",)),
    _lang("curry", "Curry", "ml_func", (".curry",)),
    _lang("clean", "Clean", "ml_func", (".icl", ".dcl"), lc=("//",), bc=(("/*", "*/"),)),
    _lang("roc", "Roc", "ml_func", (".roc",), lc=("#",)),
    _lang("unison", "Unison", "ml_func", (".u",), lc=("--",)),
    _lang("koka", "Koka", "c_brace", (".kk",)),
    _lang("grain", "Grain", "c_brace", (".gr",)),
    _lang("flint", "Flix", "c_brace", (".flix",)),
    _lang("kdl_ml", "Ante", "ml_func", (".an",)),
    _lang("clojure", "Clojure", "lisp_paren", (".clj", ".cljc", ".edn")),
    _lang("clojurescript", "ClojureScript", "lisp_paren", (".cljs",)),
    _lang("commonlisp", "Common Lisp", "lisp_paren", (".lisp", ".lsp", ".asd"), aliases=("cl",)),
    _lang("scheme", "Scheme", "lisp_paren", (".scm", ".ss")),
    _lang("racket", "Racket", "lisp_paren", (".rkt",)),
    _lang("elisp", "Emacs Lisp", "lisp_paren", (".el",)),
    _lang("fennel", "Fennel (Lua Lisp)", "lisp_paren", (".fnl",)),
    _lang("janet", "Janet", "lisp_paren", (".janet",), lc=("#",), bc=()),
    _lang("hy", "Hy (Python Lisp)", "lisp_paren", (".hy",)),
    _lang("carp", "Carp", "lisp_paren", (".carp",)),
    _lang("picolisp", "PicoLisp", "lisp_paren", (".l",), lc=("#",)),
    _lang("autolisp", "AutoLISP", "lisp_paren", (".autolisp",)),
    _lang("dylan", "Dylan", "ruby_end", (".dylan",), lc=("//",), bc=(("/*", "*/"),)),
    _lang("lfe", "LFE (Lisp Flavoured Erlang)", "lisp_paren", (".lfe",)),
    _lang("shen", "Shen", "lisp_paren", (".shen",)),
    # --- Modern & Classic Systems / Native Languages (151-185) ---
    _lang("ada", "Ada", "ruby_end", (".adb", ".ads"), lc=("--",)),
    _lang("pascal", "Pascal / Free Pascal", "ruby_end", (".pas", ".pp"), lc=("//",), bc=(("{", "}"), ("(*", "*)"))),
    _lang("delphi", "Delphi / Object Pascal", "ruby_end", (".dpr", ".dpk"), lc=("//",), bc=(("{", "}"), ("(*", "*)"))),
    _lang("fortran", "Fortran", "ruby_end", (".f90", ".f95", ".f03", ".f08", ".f", ".for"), lc=("!",)),
    _lang("modula2", "Modula-2", "ruby_end", (".mod", ".def"), lc=(), bc=(("(*", "*)"),)),
    _lang("oberon", "Oberon", "ruby_end", (".ob2", ".obn"), lc=(), bc=(("(*", "*)"),)),
    _lang("eiffel", "Eiffel", "ruby_end", (".e",), lc=("--",)),
    _lang("carbon", "Carbon", "c_brace", (".carbon",)),
    _lang("c3", "C3", "c_brace", (".c3", ".c3i")),
    _lang("hare", "Hare", "c_brace", (".ha",)),
    _lang("beef", "Beef", "c_brace", (".bf",)),
    _lang("vale", "Vale", "c_brace", (".vale",)),
    _lang("jai", "Jai", "c_brace", (".jai",)),
    _lang("pony", "Pony", "ruby_end", (".pony",), lc=("//",), bc=(("/*", "*/"),)),
    _lang("chapel", "Chapel", "c_brace", (".chpl",)),
    _lang("vala", "Vala", "c_brace", (".vala", ".vapi")),
    _lang("genie", "Genie", "py_indent", (".gs",)),
    _lang("ballerina", "Ballerina", "c_brace", (".bal",)),
    _lang("ceylon", "Ceylon", "c_brace", (".ceylon",)),
    _lang("fantom", "Fantom", "c_brace", (".fan",)),
    _lang("gosu", "Gosu", "c_brace", (".gsp",)),
    _lang("pike", "Pike", "c_brace", (".pike", ".pmod")),
    _lang("io", "Io", "c_brace", (".io",)),
    _lang("red", "Red", "enterprise", (".red", ".reds"), lc=(";",)),
    _lang("rebol", "REBOL", "enterprise", (".reb",), lc=(";",)),
    _lang("forth", "Forth", "enterprise", (".fth", ".fs4", ".4th"), lc=("\\",), bc=(("(", ")"),)),
    _lang("factor", "Factor", "enterprise", (".factor",), lc=("!",)),
    _lang("smalltalk", "Smalltalk / Pharo", "enterprise", (".st",), lc=(), bc=(("\"", "\""),)),
    _lang("vbnet", "Visual Basic .NET", "ruby_end", (".vb",), lc=("'",)),
    _lang("vba", "VBA", "ruby_end", (".vba", ".bas", ".cls"), lc=("'",)),
    _lang("vbscript", "VBScript", "ruby_end", (".vbs",), lc=("'",)),
    _lang("freebasic", "FreeBASIC", "ruby_end", (".bi",), lc=("'",)),
    _lang("purebasic", "PureBasic", "ruby_end", (".pb", ".pbi"), lc=(";",)),
    _lang("gambas", "Gambas", "ruby_end", (".gambas",), lc=("'",)),
    _lang("boo", "Boo", "py_indent", (".boo",)),
    # --- Assembly, IR, Bytecode & Low-Level Languages (186-198) ---
    _lang("x86asm", "x86/x64 Assembly", "asm_semi", (".asm", ".nasm", ".masm", ".s", ".S"), aliases=("asm", "assembly", "nasm", "masm")),
    _lang("armasm", "ARM / AArch64 Assembly", "asm_semi", (".arm", ".aarch64"), lc=(";", "//", "@")),
    _lang("riscv", "RISC-V Assembly", "asm_semi", (".riscv",), lc=("#", "//")),
    _lang("mips", "MIPS Assembly", "asm_semi", (".mips",), lc=("#",)),
    _lang("wat", "WebAssembly Text (WAT)", "lisp_paren", (".wat", ".wast"), lc=(";;",), bc=(("(;", ";)"),)),
    _lang("llvm", "LLVM IR", "asm_semi", (".ll",), lc=(";",), auto_watch=False),
    _lang("mlir", "MLIR", "c_brace", (".mlir",)),
    _lang("ptx", "NVIDIA PTX", "asm_semi", (".ptx",), lc=("//",), bc=(("/*", "*/"),), auto_watch=False),
    _lang("spirv", "SPIR-V Assembly", "asm_semi", (".spvasm",), lc=(";",), auto_watch=False),
    _lang("cil", "CIL / MSIL (.NET IL)", "asm_semi", (".il",), lc=("//",), bc=(("/*", "*/"),), auto_watch=False),
    _lang("jasmin", "JVM Jasmin", "asm_semi", (".jasm",), lc=(";",), auto_watch=False),
    _lang("smali", "Smali (Dalvik)", "asm_semi", (".smali",), lc=("#",), auto_watch=False),
    _lang("ebpf", "bpftrace / eBPF", "c_brace", (".bt",)),
    # --- Smart Contracts, Shells, Automation & Query Languages (199-225) ---
    _lang("solidity", "Solidity", "c_brace", (".sol",)),
    _lang("vyper", "Vyper", "py_indent", (".vy",)),
    _lang("move", "Move (Sui/Aptos)", "c_brace", (".move",)),
    _lang("cairo", "Cairo (Starknet)", "c_brace", (".cairo",)),
    _lang("sway", "Sway (Fuel)", "c_brace", (".sw",)),
    _lang("clarity", "Clarity", "lisp_paren", (".clar",)),
    _lang("func", "FunC (TON)", "c_brace", (".fc",)),
    _lang("tact", "Tact (TON)", "c_brace", (".tact",)),
    _lang("bash", "Bash / POSIX Shell", "shell_hash", (".sh", ".bash"), aliases=("sh", "shell")),
    _lang("zsh", "Zsh", "shell_hash", (".zsh",)),
    _lang("fish", "Fish Shell", "shell_hash", (".fish",)),
    _lang("ksh", "KornShell (ksh)", "shell_hash", (".ksh",)),
    _lang("csh", "C Shell (csh/tcsh)", "shell_hash", (".csh", ".tcsh")),
    _lang("powershell", "PowerShell", "script_brace", (".ps1", ".psm1", ".psd1"), lc=("#",), bc=(("<#", "#>"),), aliases=("ps1", "pwsh")),
    _lang("batch", "Windows Batch (CMD)", "shell_hash", (".bat", ".cmd"), lc=("::", "REM ", "rem ")),
    _lang("autohotkey", "AutoHotkey", "script_brace", (".ahk",), lc=(";",), bc=(("/*", "*/"),), aliases=("ahk",)),
    _lang("autoit", "AutoIt", "ruby_end", (".au3",), lc=(";",)),
    _lang("applescript", "AppleScript", "ruby_end", (".applescript", ".scpt"), lc=("--", "#"), bc=(("(*", "*)"),)),
    _lang("sql", "SQL", "sql_dash", (".sql",)),
    _lang("plpgsql", "PL/pgSQL", "sql_dash", (".pgsql",)),
    _lang("tsql", "T-SQL (SQL Server)", "sql_dash", (".tsql",)),
    _lang("plsql", "PL/SQL (Oracle)", "sql_dash", (".pls", ".plb", ".pks", ".pkb")),
    _lang("cypher", "Cypher (Neo4j)", "sql_dash", (".cypher", ".cql"), lc=("//",), bc=(("/*", "*/"),)),
    _lang("sparql", "SPARQL", "sql_dash", (".rq", ".sparql"), lc=("#",)),
    _lang("kql", "KQL (Kusto)", "sql_dash", (".kql",), lc=("//",)),
    _lang("prql", "PRQL", "shell_hash", (".prql",)),
    _lang("promql", "PromQL", "shell_hash", (".promql",)),
    # --- Enterprise, Scientific, Array & Build/Infra/Markup Languages (226-250) ---
    _lang("cobol", "COBOL", "enterprise", (".cob", ".cbl", ".cpy"), lc=("*>", "*")),
    _lang("abap", "SAP ABAP", "enterprise", (".abap",), lc=("*", "\"")),
    _lang("apex", "Salesforce Apex", "c_brace", (".apex",)),
    _lang("pli", "PL/I", "enterprise", (".pli", ".pl1"), lc=(), bc=(("/*", "*/"),)),
    _lang("rexx", "REXX", "enterprise", (".rexx", ".rex"), lc=("--",), bc=(("/*", "*/"),)),
    _lang("sas", "SAS", "enterprise", (".sas",), lc=("*",), bc=(("/*", "*/"),)),
    _lang("stata", "Stata", "enterprise", (".do", ".ado"), lc=("//", "*"), bc=(("/*", "*/"),)),
    _lang("wolfram", "Wolfram / Mathematica", "enterprise", (".wl", ".wls"), lc=(), bc=(("(*", "*)"),)),
    _lang("apl", "APL", "enterprise", (".apl", ".dyalog"), lc=("⍝",)),
    _lang("jlang", "J", "enterprise", (".ijs",), lc=("NB.",)),
    _lang("q_kdb", "q / kdb+", "enterprise", (".q",), lc=("/",)),
    _lang("bqn", "BQN", "enterprise", (".bqn",), lc=("#",)),
    _lang("uiua", "Uiua", "enterprise", (".ua",), lc=("#",)),
    _lang("mql", "MQL4 / MQL5", "c_brace", (".mq4", ".mq5", ".mqh")),
    _lang("makefile", "Makefile", "shell_hash", (".mk",), filenames=("Makefile", "GNUmakefile")),
    _lang("cmake", "CMake", "shell_hash", (".cmake",), filenames=("CMakeLists.txt",)),
    _lang("dockerfile", "Dockerfile", "shell_hash", (".dockerfile",), filenames=("Dockerfile",)),
    _lang("hcl", "Terraform / HCL", "script_brace", (".tf", ".tfvars", ".hcl"), aliases=("terraform",)),
    _lang("nix", "Nix", "script_brace", (".nix",), lc=("#",), bc=(("/*", "*/"),)),
    _lang("graphql", "GraphQL", "script_brace", (".graphql", ".gql"), lc=("#",), bc=()),
    _lang("protobuf", "Protocol Buffers", "c_brace", (".proto",), aliases=("proto",)),
    _lang("prisma", "Prisma Schema", "c_brace", (".prisma",)),
    _lang("css", "CSS / SCSS / Less", "script_brace", (".css", ".scss", ".less"), auto_watch=False),
    _lang("html", "HTML / XML / SVG", "markup_data", (".html", ".htm", ".xml"), auto_watch=False),
    _lang("json_yaml", "JSON / YAML / TOML / Markdown", "markup_data", (".json", ".yaml", ".yml", ".toml", ".md"), aliases=("json", "yaml", "toml", "markdown"), auto_watch=False),
)

LANGUAGE_CATALOG: dict[str, CatalogLanguage] = {item.id: item for item in _RAW_CATALOG}

CATALOG_ALIASES: dict[str, str] = {}
for _item in _RAW_CATALOG:
    CATALOG_ALIASES[_item.id.lower()] = _item.id
    CATALOG_ALIASES[_item.display_name.lower()] = _item.id
    for _alias in _item.aliases:
        CATALOG_ALIASES[_alias.lower()] = _item.id

AUTO_WATCH_EXTENSION_MAP: dict[str, str] = {}
ALL_EXTENSION_MAP: dict[str, str] = {}
FILENAME_MAP: dict[str, str] = {}

for _item in _RAW_CATALOG:
    for _fname in _item.filenames:
        FILENAME_MAP.setdefault(_fname.lower(), _item.id)
    for _ext in _item.extensions:
        ext_low = _ext.lower()
        target = _item.native_ts_target or _item.id
        ALL_EXTENSION_MAP.setdefault(ext_low, target)
        if _item.auto_watch:
            AUTO_WATCH_EXTENSION_MAP.setdefault(ext_low, target)


def resolve_language_name(name: str) -> str | None:
    """Resolve a language name or alias (e.g. 'c+', 'c#', 'luau', 'rbxlua') to canonical ID."""
    key = name.strip().lower()
    if not key:
        return None
    resolved = CATALOG_ALIASES.get(key)
    if resolved is None:
        return None
    entry = LANGUAGE_CATALOG[resolved]
    return entry.native_ts_target or entry.id


def get_catalog_language(language: str) -> CatalogLanguage | None:
    """Return CatalogLanguage metadata for `language` (canonical ID or alias)."""
    key = language.strip().lower()
    if key in LANGUAGE_CATALOG:
        return LANGUAGE_CATALOG[key]
    canonical = CATALOG_ALIASES.get(key)
    return LANGUAGE_CATALOG.get(canonical) if canonical else None


def detect_catalog_language(path: Path | str, *, include_non_watch: bool = False) -> str | None:
    """Detect language ID from filename or extension across all 250 registered languages."""
    p = Path(path)
    fname = p.name.lower()
    if fname in FILENAME_MAP:
        return FILENAME_MAP[fname]
    suffix = p.suffix.lower()
    if not suffix:
        return None
    if include_non_watch:
        return ALL_EXTENSION_MAP.get(suffix)
    return AUTO_WATCH_EXTENSION_MAP.get(suffix)


def search_catalog_languages(query: str = "") -> list[CatalogLanguage]:
    """Filter the 250-language catalog by ID, display name, alias, or extension."""
    q = query.strip().lower()
    if not q:
        return list(_RAW_CATALOG)
    out: list[CatalogLanguage] = []
    for item in _RAW_CATALOG:
        if (
            q in item.id.lower()
            or q in item.display_name.lower()
            or q in item.family.lower()
            or any(q in a.lower() for a in item.aliases)
            or any(q in e.lower() for e in item.extensions)
        ):
            out.append(item)
    return out
