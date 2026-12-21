"""The hdl-scope command: `hdl-scope sv|vhdl|wave ARGS...` runs that tool's command line.

The tools keep their own commands too (slang-scope, vhdl-scope, wave-scope), with the same
arguments and output.
"""

from __future__ import annotations

import sys

from . import __version__

TOOLS = {
    "sv": ("slang-scope", "SystemVerilog design: index it with slang and query the index"),
    "vhdl": ("vhdl-scope", "VHDL design: index it with GHDL and query the index"),
    "wave": ("wave-scope", "simulation trace (VCD, FST, GHW), alone or with a design index"),
}

USAGE = "usage: hdl-scope {sv,vhdl,wave,report} ARGS...  (hdl-scope TOOL --help for its " \
    "commands)\n\n" + \
    "\n".join(f"  {name:<5} {text}  (same as `{cmd}`)" for name, (cmd, text) in TOOLS.items()) \
    + "\n  report Markdown with live WaveDrom diagrams and command output, to PDF or HTML"


def run(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0 if argv else 2
    if argv[0] == "--version":
        print(f"hdl-scope {__version__}")
        return 0
    tool, rest = argv[0], argv[1:]
    if tool == "sv":
        from .sv import cli
        return cli.run(rest)
    if tool == "vhdl":
        from .vhdl import cli
        return cli.run(rest)
    if tool == "wave":
        from .wave import cli
        return cli.main(rest)
    if tool == "report":
        from . import report
        return report.main(rest)
    print(f"hdl-scope: unknown tool {tool!r}\n\n{USAGE}", file=sys.stderr)
    return 2


def main() -> None:
    try:
        sys.exit(run(sys.argv[1:]))
    except BrokenPipeError:
        sys.exit(0)


if __name__ == "__main__":
    main()
