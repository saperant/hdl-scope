---
name: hdl-scope
description: Debug and explore RTL (SystemVerilog, Verilog or VHDL) and its simulation traces with an elaborated index instead of grep, $display or a waveform viewer. Use when a question depends on the hierarchy, parameters or generics, what drives or reads a signal, clocks and registers, or when a simulation or test failed and you need to know why a signal had its value.
---

# hdl-scope

`hdl-scope` answers questions about a hardware design that text search cannot, and
questions about a simulation that would otherwise cost a rerun with prints. It indexes two
things once, and every query after that reads only the index (tens of milliseconds):

- the **elaborated design**: instances with their resolved parameters or generics, every
  assignment with what it reads and the conditions around it, clocks, resets, generate
  branches that are on or off. SystemVerilog and Verilog go through slang, VHDL through GHDL.
  Both give the same commands and output.
- a **simulation trace** (VCD, FST, GHDL's GHW): every value at every cycle, joined with
  the design so that `why` can name the assignment that produced a value.

Use `rg` for free text and comments. Code that is not elaborated has no signals in the index:
`whynot NAME` says which condition switched it off.

## Start

```
hdl-scope status                                  # is there an index here? is it stale?
hdl-scope build -f files.f --top soc_top          # SystemVerilog: arguments go to slang
hdl-scope build --top soc_top -f files.f          # VHDL (.vhd files): files in dependency
                                                  #   order, --work=LIB, -gNAME=VALUE
hdl-scope build --trace sim/run.fst --index .slang-scope/index.db   # a trace, with the design
```

The language comes from the files the build names (also inside `-f` lists). Every other
command finds the nearest index above the current directory; `--db FILE` names one, and
`hdl-scope sv ...` or `hdl-scope vhdl ...` says which language when a directory has both.
After the sources change, add `--rebuild-if-stale` to a query, or run `rebuild`. After a new
simulation run, `hdl-scope wave rebuild`.

A build keeps going on imperfect input: read `status` and `diags --errors`. A VHDL build
needs GHDL to accept every unit the top needs, and a value for each generic of the top.

## The design: which command

| Question | Command |
|---|---|
| What is in this design? | `status`, `tree --depth 2`, `files` |
| Where is X defined / used? | `def X`, `refs X` (`--role w`: writes only) |
| I am reading a source line: what is it in the design? | `at file.sv:LINE` |
| Why is this instance, block or line not in the design? | `whynot NAME` or `whynot FILE:LINE` |
| Where is a module / entity instantiated, with which parameters? | `insts M` |
| What is inside it? Parameters and connections of one instance? | `outline M`, `show PATH` |
| What assigns this signal? What reads it? | `drivers SIG`, `loads SIG` |
| The logic up to the registers, either way | `fanin SIG`, `fanout SIG` (`--depth N`, `--through-regs`, `--data-only`) |
| How does A reach B? | `path A B` (`--data-only`, `--avoid SIG`) |
| Registers, their clock and reset; clock domain crossings | `regs [INST] --roots`, `cdc [INST]` |
| Loops, multiple drivers, undriven / unread, floating inputs, no reset | `check [INST]` (`--baseline FILE --fail` in CI) |
| State machines and their transitions | `fsm [INST]` (`--format mermaid`) |
| What did my change do to the design? | `diff --against main` (SystemVerilog), `diff OLD.db` |
| Netlist / SDC names of an RTL signal, or the reverse | `names NAME` |
| Anything else | `sql "SELECT ..."` with `schema` |

## A failing simulation: the loop

1. Build the trace with the design index (above). `wave status` shows the clock and reset
   it picked; `xcheck` lists x or z after reset, which is often the bug itself.
2. Find the first bad value: `when 'tb.dut.y != tb.exp_y' --first 1`, or `changes SIG`.
   A test that reports a time: `value SIG @125ns` gives the cycle (`since @N`).
3. Ask why: `why SIG @N` prints the assignment that drove the value, each `if` / `case`
   level with the values it was decided by, and what it read one cycle earlier. Follow a
   `reads` value with another `why`, or `--depth 2`. `why-not SIG == V @N` gives the
   condition that kept the value you expected from being assigned. A memory read shows
   the word it read (`mem[2]`); `why top.u.mem[2] @N` gives the edge that wrote it. With
   no assignment taken, follow the open ones (`<?`): a condition was unknown.
4. Around it: `wave show @8..12 SIG a b c` (a row per cycle), `ports u_fir @1041`,
   `txn u_fir.in` (valid/ready transfers, stalls, protocol breaks), `glitches SIG`.
5. A rule over the whole run instead of one cycle: `wave check 'req |-> ##[1:4] ack'`.
6. With a passing run (an earlier commit, or the same test before a change): start here.
   `why SIG @T --vs pass.fst` begins at the first cycle where SIG differs from the passing
   run, follows the inputs that differ back, and stops at the assignment whose inputs are
   the same in both runs: the place they part, in one call. `wave diff pass.fst --first`
   gives the first cycle where any signal differs.
7. Repeat one step back until a value is wrong for a reason you can see in the RTL. Then
   `export SIG... @A..B --gtkw view.gtkw` hands it to a person, or better, a report with
   the evidence drawn (below).

## Handing it over: diagrams and a PDF report

Each of these draws a [WaveDrom](https://wavedrom.com) diagram: `--wavedrom fig.svg` writes
the picture, `--wavedrom -` prints the WaveJSON.

- `export SIG... @A..B --marker @N --wavedrom fig.svg`: the cycles around the failure.
- `wave diff pass.fst SIG... --wavedrom fig.svg`: both runs lane under lane, red where they
  differ, a line at the first difference.
- `bits SIG @N --vs pass.fst`: which fields of a register differ between the runs (the
  members of its packed struct, or `--fields mode:3:1,en:0`); `--wavedrom` draws the map.
- `schematic SIG --depth 2 --wavedrom fig.svg`: the gates and flip-flops in front of a
  signal, from its source; `cdc --unsynced --wavedrom fig.svg`: both sides of each
  crossing, coloured by clock.

To hand a root cause to a person, write it up in Markdown with these commands in
`hdl-scope` blocks (each runs when the report is made; `--wavedrom -` becomes a figure, any
other output is shown as printed) and run `hdl-scope report bug.md --strict`: a PDF beside
it. The hdl-scope-report skill has the template; `examples/*/report.md` are complete ones.

`@N` is cycle N: what rising edge N+1 samples. A register loaded at edge N shows its new
value at `@N`; what loaded it is at `@N-1`. `@reset` is the first cycle out of reset.
The trace commands (`value`, `why`, `when`, `changes`, `txn`, `cover`, `xcheck`, ...) need
no `wave` in front; the ones a design command shares a name with (`status`, `show`, `check`,
`diff`, `rebuild`) do.

## Names

- Full path `soc_top.u_core.u_fifo.wr_ptr_q`, by module or entity `fifo.wr_ptr_q`, package
  member `pkg::state_e` (VHDL: `pkg.state_t`), bare name or wildcard `*fifo*`.
- Part of a signal as in the source: `bus[7:0]`, `mem[3]`, `req.data[3:0]`. Anything the
  tool prints can be pasted back. VHDL names are not case sensitive.
- An ambiguous name lists its candidates; one that matches nothing gets close names. Pick
  one and ask again (with `--json`: `candidates`, `suggestions`).
- Trace conditions are Verilog expressions (`8'h2a`, `$rose(x)`, `$past(x, 2)`); for VHDL
  also VHDL (`"state_q = EMIT and valid = '1'"`), enum labels in any case.

## Reading the output

One result per line, `file:line: text`. In `drivers` and `fanin`, `data` is what the value is
computed from and `ctrl` the conditions around the assignment and the index of the target;
`.name` is a signal of the same instance as the one asked about. A VHDL design prints in the
same words: a signal or port is a `var`, a generic a `param`, a process `process`.

Every command takes `--json` (records), `--limit N` (default 60, 0 = all). An agent host
can run `hdl-scope mcp --cwd DIR` as an MCP server: its `hdl_scope` tool takes these command
lines without `hdl-scope`, and `hdl_scope_batch` several at once.

For more on one tool: skills/slang-scope, skills/vhdl-scope and skills/wave-scope.
