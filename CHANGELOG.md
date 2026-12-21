# Changelog

## 0.7.0 (unreleased)

The first release as one package. It replaces slang-scope, vhdl-scope and wave-scope,
whose commands and Python imports keep working under their old names.

- **One command.** `hdl-scope` works out the language from the build files (.sv/.v or
  .vhd), finds the nearest index of either language, and sends trace questions (`value`,
  `why`, `when`, ...) to the trace index. `hdl-scope sv|vhdl|wave` names a tool directly.
- **One shared core** for SystemVerilog and VHDL: indexing, tracing, queries, checks,
  diff and explanations, with the same output for both languages.
- **For agents:** a single MCP server (`hdl-scope mcp`) and a single skill. The skill now
  ships with the package: `hdl-scope skill` prints it, and `--install` writes it to
  `~/.claude/skills/hdl-scope/`.
- **`why SIG @T --vs PASS`** starts at the first cycle where a signal differs from a
  passing run and follows the inputs that differ, back to the assignment where the two
  runs part. One call finds all 18 bugs of the benchmark.
- **`why` through memories:** a read like `mem[rd_ptr]` names the word read and its index,
  even when the trace has no memory words, and `why top.u.mem[2] @N` finds the edge that
  wrote that word.
- **`why` in combinational blocks:** a default that a later assignment overrides is marked
  `overridden`, and a condition that reads the block's own output is `unknown`.
- `why` accepts a time just past the end of a trace (GHDL stops before the failing check's
  edge) and reads part-selects such as `tick_q[2:0]`.
- **WaveDrom diagrams and PDF bug reports** (`hdl-scope report BUG.md`).
- **For people at a terminal:** colored answers (`NO_COLOR` and `HDL_SCOPE_COLOR` are
  respected), and `hdl-scope doctor`, which says what the install can do and how to add
  what is missing.
- **bench/:** generated bugs in SystemVerilog and VHDL designs, with a scorer that measures
  how quickly `why` reaches each bug.

The versions before 0.7.0 were the three separate tools.
