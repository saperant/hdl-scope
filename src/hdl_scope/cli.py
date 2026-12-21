"""The hdl-scope command: one entry point for SystemVerilog, VHDL and simulation traces.

    hdl-scope build --top top rtl/*.sv        # the language from the files: slang-scope
    hdl-scope build --top top rtl/*.vhd       # ... or vhdl-scope
    hdl-scope build --trace sim/run.fst       # a trace: wave-scope
    hdl-scope drivers top.u_core.result_q     # the design index found here, of either language
    hdl-scope why top.u_core.result_q @1042   # the trace index, joined with the design
    hdl-scope sv ... / vhdl ... / wave ...    # one tool by name

A design command reads the index named by --db, $SLANG_SCOPE_DB or $VHDL_SCOPE_DB, or the
nearest .slang-scope/index.db or .vhdl-scope/index.db above the current directory. The
commands about a trace (value, why, when, txn, ...) go to the trace tool as they are; the
ones a design tool also has (status, show, check, diff, rebuild) take `wave` first.
The tools keep their own commands too (slang-scope, vhdl-scope, wave-scope).
"""

from __future__ import annotations

import os
import sys

from . import __version__

TOOLS = {
    "sv": ("slang-scope", "SystemVerilog design: index it with slang and query the index"),
    "vhdl": ("vhdl-scope", "VHDL design: index it with GHDL and query the index"),
    "wave": ("wave-scope", "simulation trace (VCD, FST, GHW), alone or with a design index"),
}

# commands that are about a trace: they need no `wave` in front. value and why are also
# slang-scope's older commands on a dump it attaches (`hdl-scope sv value ...`)
TRACE_ONLY = {"value", "why", "signals", "changes", "scopes", "ports", "txn", "export",
              "why-not", "unmatched", "cover", "toggles", "glitches", "xcheck", "when",
              "bits"}

SV_EXT = (".sv", ".v", ".svh", ".vh", ".svi", ".svp", ".verilog")
VHDL_EXT = (".vhd", ".vhdl", ".vho", ".vht")

USAGE = f"""\
usage: hdl-scope COMMAND [ARGS...]          (hdl-scope {{sv,vhdl,wave}} --help for its commands)

  build ARGS            index a design; the language comes from its files (.sv, .v / .vhd)
  build --trace FILE    index a simulation trace (VCD, FST, GHW)
  COMMAND ARGS          a query on the design index found here (drivers, fanin, tree, ...)
  value, why, when ...  a query on the trace index (wave COMMAND for status, show, diff)
  mcp [--cwd DIR]       serve all of it as MCP tools on stdin / stdout
  report FILE.md        a bug report with live WaveDrom diagrams, to PDF or HTML
  doctor                what this install can do (SystemVerilog, VHDL, traces, PDF), and
                        the indexes found here
  skill [--install]     the guide for AI agents (SKILL.md): print it, or install it

{chr(10).join(f"  {name:<5} ARGS...      {text} (same as `{cmd}`)"
              for name, (cmd, text) in TOOLS.items())}
"""


class Ambiguous(Exception):
    """Which tool a command line is for cannot be told: the message says how to say it."""


def _words_of_files(args: list[str], seen: set[str] | None = None) -> list[str]:
    """The arguments, with the contents of the command files they name (-f, -F, -C)."""
    seen = seen if seen is not None else set()
    out: list[str] = []
    it = iter(range(len(args)))
    for n in it:
        a = args[n]
        if a in ("-f", "-F", "-C") and n + 1 < len(args):
            path = args[n + 1]
            next(it, None)
            full = os.path.abspath(path)
            if full in seen:
                continue
            seen.add(full)
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = " ".join(line.split("#", 1)[0].split("//", 1)[0] for line in f)
            except OSError:
                continue
            base = os.path.dirname(path)
            words = [os.path.join(base, w) if w.endswith((*SV_EXT, *VHDL_EXT)) else w
                     for w in text.split()]
            out += _words_of_files(words, seen)
        else:
            out.append(a)
    return out


def build_language(args: list[str]) -> str:
    """sv, vhdl or wave: which tool a `build` command line is for."""
    if any(a == "--trace" or a.startswith("--trace=") for a in args):
        return "wave"
    words = _words_of_files(args)
    sv = [w for w in words if w.lower().endswith(SV_EXT)]
    vhdl = [w for w in words if w.lower().endswith(VHDL_EXT)]
    if sv and vhdl:
        raise Ambiguous(f"the build names SystemVerilog ({sv[0]}) and VHDL ({vhdl[0]}) files: "
                        "one index holds one language; build each with `hdl-scope sv build` "
                        "or `hdl-scope vhdl build`")
    if vhdl or any(w.startswith("--work=") for w in words):
        return "vhdl"
    return "sv"


def _is_vhdl_index(path: str) -> bool:
    import sqlite3

    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return con.execute("SELECT 1 FROM meta WHERE key='ghdl'").fetchone() is not None
        finally:
            con.close()
    except sqlite3.Error:
        return False


def index_language(args: list[str]) -> str:
    """sv or vhdl: whose index a design command reads."""
    from .sv import db as sv_db
    from .vhdl import db as vhdl_db

    for n, a in enumerate(args):
        path = a[len("--db="):] if a.startswith("--db=") else (
            args[n + 1] if a == "--db" and n + 1 < len(args) else None)
        if path:
            return "vhdl" if os.path.exists(path) and _is_vhdl_index(path) else "sv"
    if os.environ.get(sv_db.KIND.env):
        return "sv"
    if os.environ.get(vhdl_db.KIND.env):
        return "vhdl"
    d = os.getcwd()
    while True:
        here = [lang for lang, kind in (("sv", sv_db.KIND), ("vhdl", vhdl_db.KIND))
                if os.path.exists(os.path.join(d, kind.default_db))]
        if len(here) == 2:
            raise Ambiguous(f"{d} has both a SystemVerilog and a VHDL index: say which, with "
                            "`hdl-scope sv ...` or `hdl-scope vhdl ...` (or --db FILE)")
        if here:
            return here[0]
        parent = os.path.dirname(d)
        if parent == d:
            return "sv"  # no index anywhere: its message says how to build one
        d = parent


def route(argv: list[str]) -> tuple[str, list[str]]:
    """(tool, its arguments) for an hdl-scope command line."""
    head, rest = argv[0], argv[1:]
    if head in TOOLS:
        return head, rest
    if head == "build":
        return build_language(rest), argv
    if head in TRACE_ONLY:
        return "wave", argv
    return index_language(rest), argv


def run_tool(tool: str, args: list[str]) -> int:
    if tool == "sv":
        from .sv import cli
        return cli.run(args)
    if tool == "vhdl":
        from .vhdl import cli
        return cli.run(args)
    from .wave import cli
    return cli.main(args)


def run(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE, end="")
        return 0 if argv else 2
    if argv[0] == "--version":
        print(f"hdl-scope {__version__}")
        return 0
    if argv[0] == "report":
        from . import report
        return report.main(argv[1:])
    if argv[0] in ("doctor", "skill"):
        from . import doctor
        return getattr(doctor, argv[0])(argv[1:])
    if argv[0] == "mcp":
        from . import mcp
        return mcp.serve(argv[1:])
    try:
        tool, args = route(argv)
    except Ambiguous as ex:
        print(f"hdl-scope: {ex}", file=sys.stderr)
        return 2
    return run_tool(tool, args)


def main() -> None:
    try:
        sys.exit(run(sys.argv[1:]))
    except BrokenPipeError:
        sys.exit(0)


if __name__ == "__main__":
    main()
