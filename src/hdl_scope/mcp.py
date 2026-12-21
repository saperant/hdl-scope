"""`hdl-scope mcp`: the commands as tools of a Model Context Protocol server on stdio, so
that an agent calls them directly, in a process that stays warm between calls.

No dependency: the protocol is JSON-RPC 2.0, one message per line. Two tools: `hdl_scope`
runs one command line, `hdl_scope_batch` several. Their output is what the command line
prints (or its JSON with --json); an error comes back as the tool's error text.
`slang-scope mcp` is the same server with slang-scope's commands (Server).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shlex
import sys
from collections.abc import Callable
from dataclasses import dataclass

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

SV_GUIDE = """\
Explore an elaborated SystemVerilog / Verilog design (slang-scope). Give the command line \
without `slang-scope`, e.g. `fanin top.u_core.result_o --depth 3`.
Start a session with `status` (or `build -f files.f --top TOP` when there is no index).
Which command:
- hierarchy and parameters: tree [PATH] --depth N, show PATH, insts MODULE, outline MODULE
- definitions and uses: def NAME, refs NAME (--role w), at FILE:LINE (what a source line is)
- data flow: drivers PATH, loads PATH, fanin PATH, fanout PATH, path A B (--data-only)
- clocks, resets, checks: regs [INST] --roots, cdc [INST], check [INST], fsm [INST]
- not in the design: whynot NAME | FILE:LINE; after synthesis: names NAME
- assertions and binds: asserts [INST], binds [PATTERN]
- changes: diff --against main (or diff OLD.db)
- simulation dump: wave FILE.vcd once, then value SIG --at T, why SIG --at T, fsm --cover
- anything else: sql "SELECT ...", schema
Names: full paths (top.u_core.sig), module.sig, pkg::NAME, wildcards, bit selects \
(sig[7:0], s.field). An ambiguous name lists its candidates; a typo gets close names.
Options: --limit N (default 60, 0 = all), --json for records."""


GUIDE = """\
Explore a hardware design, SystemVerilog or VHDL, and its simulation traces (hdl-scope). \
Give the command line without `hdl-scope`, e.g. `fanin top.u_core.result_o --depth 3`.
Start a session with `status`; with no index, `build -f files.f --top TOP` (the language \
comes from the files: .sv / .v or .vhd) and, for a simulation, `build --trace run.fst`.
Design (the index of the elaborated RTL):
- hierarchy and parameters: tree [PATH] --depth N, show PATH, insts MODULE, outline MODULE
- definitions and uses: def NAME, refs NAME (--role w), at FILE:LINE (what a source line is)
- data flow: drivers PATH, loads PATH, fanin PATH, fanout PATH, path A B (--data-only)
- clocks, resets, checks: regs [INST] --roots, cdc [INST], check [INST], fsm [INST]
- not in the design: whynot NAME | FILE:LINE; after synthesis: names NAME
- changes: diff --against main (SystemVerilog) or diff OLD.db
- anything else: sql "SELECT ...", schema
Simulation (the trace index, joined with the design's):
- wave status, value SIG @T, when "COND" --first N, changes SIG, wave show @A..B SIG...
- why SIG @T (the assignment, the branch taken, the values it read), why-not SIG == VAL @T
- with a passing run: why SIG @T --vs PASS.vcd (where the two runs first part, in one call)
- wave diff GOOD.fst --first, wave check "PROPERTY", txn, cover, toggles, xcheck
Diagrams (WaveDrom; --wavedrom FILE.svg, or - for WaveJSON): export SIG... @A..B, \
wave diff GOOD.fst SIG..., bits SIG @T --vs GOOD.fst, schematic SIG, cdc; \
report BUG.md makes a PDF from Markdown whose hdl-scope blocks run these commands.
Names: full paths (top.u_core.sig), module.sig, pkg::NAME (VHDL: pkg.NAME, any case), \
wildcards, bit selects (sig[7:0], s.field). An ambiguous name lists its candidates; a typo \
gets close names. Options: --limit N (default 60, 0 = all), --json for records."""


@dataclass(frozen=True)
class Server:
    """What one server serves: its name, its tools' prefix, the guide, the command line."""

    name: str                            # hdl-scope
    tool: str                            # hdl_scope: the tools are tool and tool_batch
    guide: str
    run: Callable[[list[str]], int]      # the command line: argv -> exit code
    version: str
    skip: tuple[str, ...] = ("mcp", "completion")  # commands not served
    # where --db FILE (the server's) goes in a command line, None for one that takes none
    db_at: Callable[[list[str]], int | None] = lambda words: 1

    def tools(self) -> list[dict]:
        return [
            {"name": self.tool,
             "description": self.guide,
             "inputSchema": {"type": "object", "required": ["command"], "properties": {
                 "command": {"type": "string",
                             "description": f"one command line without `{self.name}`, e.g. "
                                            "`drivers top.u_fifo.wr_ptr_q`"}}}},
            {"name": f"{self.tool}_batch",
             "description": f"Run several {self.name} command lines in one call; each answer "
                            f"comes under a `## command` line. Same commands as {self.tool}.",
             "inputSchema": {"type": "object", "required": ["commands"], "properties": {
                 "commands": {"type": "array", "items": {"type": "string"},
                              "description": f"command lines without `{self.name}`"}}}},
        ]

    def run_line(self, line: str, db: str | None) -> tuple[int, str]:
        try:
            words = shlex.split(line)
        except ValueError as ex:
            return 2, f"cannot read the command line: {ex}"
        if words and words[0] == self.name:
            words = words[1:]
        if not words:
            return 2, "empty command: try `status`"
        if words[0] in self.skip or (len(words) > 1 and words[1] in self.skip):
            return 2, f"`{' '.join(words[:2])}` is not available here"
        at = self.db_at(words) if db and "--db" not in words else None
        if at is not None:
            words = words[:at] + ["--db", db] + words[at:]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = self.run(words)
            except SystemExit as ex:  # argparse: a usage error or --help
                code = ex.code if isinstance(ex.code, int) else 2
            except Exception as ex:  # keep serving: report the crash as the answer
                code = 1
                err.write(f"{self.name}: internal error: {ex!r}\n")
        text = out.getvalue()
        if err.getvalue().strip():
            text = (text + ("\n" if text and not text.endswith("\n") else "")
                    + err.getvalue().strip())
        return code, text.rstrip("\n") or "(no output)"

    def call(self, name: str, args: dict, db: str | None) -> dict:
        if name == self.tool:
            code, text = self.run_line(str(args.get("command", "")), db)
            return {"content": [{"type": "text", "text": text}],
                    "isError": code not in (0, 3)}
        if name == f"{self.tool}_batch":
            parts = []
            for line in args.get("commands") or []:
                _code, text = self.run_line(str(line), db)
                parts.append(f"## {line}\n{text}")
            return {"content": [{"type": "text", "text": "\n".join(parts) or "(no commands)"}],
                    "isError": False}
        raise KeyError(name)


def hdl_scope() -> Server:
    from . import __version__, cli

    def db_at(words: list[str]) -> int | None:
        """The server's --db is a design index: not for the trace tool's commands."""
        if words[0] in ("sv", "vhdl"):
            return 2 if len(words) > 1 else None
        try:
            tool, _ = cli.route(words)
        except cli.Ambiguous:
            return None
        return None if tool == "wave" else 1

    return Server("hdl-scope", "hdl_scope", GUIDE, cli.run, __version__, db_at=db_at)


def slang_scope() -> Server:
    from .sv import __version__, cli

    return Server("slang-scope", "slang_scope", SV_GUIDE, cli.run, __version__)


def serve(argv: list[str], server: Server | None = None) -> int:
    server = server or hdl_scope()
    db = None
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--db" and args:
            db = os.path.abspath(args.pop(0))
        elif a == "--cwd" and args:
            os.chdir(args.pop(0))
        elif a in ("-h", "--help"):
            print(f"usage: {server.name} mcp [--db FILE] [--cwd DIR]\n"
                  "Serve the commands as MCP tools on stdin / stdout. Register it with an "
                  f"agent, e.g.\n  claude mcp add {server.name} -- {server.name} mcp --cwd "
                  "/path/to/design", file=sys.stderr)
            return 0
        else:
            print(f"{server.name} mcp: unknown argument {a}", file=sys.stderr)
            return 2
    stdout = sys.stdout
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            _send(stdout, {"jsonrpc": "2.0", "id": None,
                           "error": {"code": -32700, "message": "parse error"}})
            continue
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:
            continue  # a notification: initialized, cancelled, ...
        try:
            if method == "initialize":
                asked = (msg.get("params") or {}).get("protocolVersion")
                result = {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": server.name, "version": server.version},
                          "instructions": server.guide}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": server.tools()}
            elif method == "tools/call":
                p = msg.get("params") or {}
                try:
                    result = server.call(p.get("name", ""), p.get("arguments") or {}, db)
                except KeyError:
                    _send(stdout, {"jsonrpc": "2.0", "id": mid, "error": {
                        "code": -32602, "message": f"unknown tool {p.get('name')}"}})
                    continue
            else:
                _send(stdout, {"jsonrpc": "2.0", "id": mid, "error": {
                    "code": -32601, "message": f"method not found: {method}"}})
                continue
        except Exception as ex:  # pragma: no cover - a bug: answer instead of dying
            _send(stdout, {"jsonrpc": "2.0", "id": mid,
                           "error": {"code": -32603, "message": repr(ex)}})
            continue
        _send(stdout, {"jsonrpc": "2.0", "id": mid, "result": result})
    return 0


def _send(stream, doc: dict) -> None:
    stream.write(json.dumps(doc) + "\n")
    stream.flush()
