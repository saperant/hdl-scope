# wave-scope — plan

A cscope for simulation traces: why a signal had the value it had at a given time, answered
in a few grep-style lines. It is a sibling of [slang-scope](../slang-scope) (SystemVerilog)
and [vhdl-scope](../vhdl-scope) (VHDL). They answer "what can drive this signal"; wave-scope
answers "what did drive it, in this run, at this cycle".

Status (2026-12-17): phases 1 to 6 are built (README.md), VHDL included. This file
is the proposal and what is open.

## The problem

In a design loop that an agent drives, most of the time goes into explaining a failure, not
running a simulation. The tools stop at the first divergence: a scoreboard names the
channel, the item and the expected and actual values; a cocotb assertion names a line. Next
comes a waveform viewer, which an agent cannot use. So the agent reads the RTL, guesses a
cause, adds a `$display`, reruns and guesses again. Each step costs a simulation.

The answer is already in two files: the trace holds every value at every time, and the
elaborated design (the slang-scope or vhdl-scope index) holds every driver and the
condition it is under. Neither tool alone answers "why".

## What it looks like

```
$ wave-scope build --trace run.fst --index .slang-scope/index.db
indexed 1 412 signals x 20 931 cycles of clk (top.clk, posedge) into .wave-scope/trace.db in 1.9s;
1 398 matched to the design, 14 trace-only (listed by `wave-scope unmatched`)

$ wave-scope value top.u_fir.acc_q @1042
top.u_fir.acc_q = 0x3f @1042 (since @1041; before 0x2a)

$ wave-scope why top.u_fir.acc_q @1042
top.u_fir.acc_q = 0x3f @1042  <- flop, clk posedge @1041 (rtl/fir.sv:91)
  <- acc_d = 0x3f @1041  (rtl/fir.sv:84 always_comb, branch `if (in_valid && in_ready)` taken)
    <- acc_q = 0x2a @1041
    <- prod = 0x15 @1041  (rtl/fir.sv:80 assign)
      <- top.u_fir.tap_q[3] = 0x07 @1041  (loaded @1038, rtl/fir.sv:72)
      <- top.u_fir.coef[3] = 0x03  (constant over the run)
    ?  in_valid = 1, in_ready = 1 @1041  (the branch condition)

$ wave-scope when top.u_fir.out_valid == 1 && top.u_fir.out_ready == 0 --first 3
@ 211   @ 212   @ 640

$ wave-scope diff good.fst bad.fst --first
first difference @1042: top.u_fir.acc_q 0x3c (good) / 0x3f (bad)
  its cause in the bad run: top.u_fir.tap_q[3] 0x04 / 0x07, loaded @1038 from top.in_data @1037
  input difference: top.in_data @1037 0x04 / 0x07  (a stimulus difference, not a design one)
```

`why` walks back to a given depth (`--depth`, default: back to the registers and one
clock edge). It follows only the branch that was taken and the driver that was active.
Signals that did not change while the target was computed are folded into one line. Every
step prints `file:line`, the value and the time.

## Commands, first set

| Command | Answers |
|---|---|
| `build --trace FILE [--index DB] [--clock SIG]` | index a VCD or FST against the elaborated design; cycles from the named or inferred clock |
| `status`, `unmatched` | what the index holds; trace signals not in the design and the reverse |
| `value SIG @T` | the value, since when, and the value before |
| `changes SIG [@T1..T2]` | every change, folded where it repeats (a counter, a clock) |
| `when EXPR [--first N]` | the cycles where a condition over signals holds |
| `why SIG @T [--depth N]` | the active cause, walked back through the taken branches and clock edges |
| `why-not SIG == V @T` | why it did not take a value: the branch that would assign it and the condition that was false |
| `txn IFACE [@T1..T2]` | transactions on a ready/valid, AXI4-Stream or bus interface, with the stalls, from the trace |
| `diff A B [--first]` | the first difference between two runs, followed back to its cause and labelled design or stimulus |
| `sql`, `schema` | everything else |

A time is `@cycle` (of the indexed clock) or `@123ns`. Signal names are the design's (as in
slang-scope: `bus[7:0]`, `req.data`), not the dumper's.

## Design

- **Two inputs, two indexes.** The trace goes into SQLite or a columnar file (per signal,
  run-length encoded per change), and queries read only the index, like the scope tools.
  The design facts come from slang-scope or vhdl-scope through their Python API
  (`Design.open()`), so the RTL is never parsed here.
- **Matching names.** Map the dumper's hierarchical names (Verilator flattens structs and
  renames generate scopes; Icarus and GHDL differ) to the index's paths; slang-scope's
  `names` already maps synthesis names back to RTL. Report what is unmatched rather than
  guess.
- **Evaluating a driver at a time.** To say which branch was taken, evaluate the conditions
  of the process that drives the signal from the trace's values. That needs each
  statement's condition as an expression the scope index stores or can return. This is
  the main open question (below). The fallback, without evaluation, is to list the drivers
  with the values of every signal they read and let the reader pick.
- **Agent-first output.** Default to a few lines, with `--json` for scripts. A skill file
  (`skills/wave-scope/SKILL.md`), as in the scope tools, teaches an agent the loop:
  first divergence, then `why`, then `diff` against a passing run.
- **Independent.** Imports no simulator and no verification framework. It reads any VCD or
  FST, so it serves cocotb, UVM, plain Verilator, Icarus and GHDL runs. A flow that wants
  more can name the trace and the `wave-scope why` line to run in its failure report.

## Phases

1. **Trace index.** Done 2026-12-10. pywellen reads both formats. Clock inference;
   `value`, `changes`, `when`. Tests on a fixture design traced by Icarus (VCD) and
   Verilator (FST), checked against pywellen read directly. Measured on a synthetic VCD
   (245 MB, 198 signals, 200k cycles, 12.4M changes): build 13.6 s and 320 MB of memory,
   index 240 MB; `value` and `changes` 0.06 s, `when` 0.3–1.1 s.
2. **Join with the design.** Name matching against slang-scope's index, `unmatched`; `why`
   without branch evaluation (drivers, with the values they read at that time).
3. **Branch evaluation.** Conditions evaluated from the trace, so `why` follows only the
   taken branch and `why-not` works. slang-scope 0.3.0 has what this needs: `ctx.expr`
   holds every if / case / loop condition as an evaluable tree (widths, signedness and
   conversions as elaborated; parameters and enum values folded; signals in the access
   table's encoding), every case has a level per item (`item`, or `arm` for a case that is
   not over named values), and `slang_scope.exprtree.evaluate` / `case_item` evaluate them
   with 4-state rules, tested against slang's constant evaluation. wave-scope supplies
   values from the trace: a ref resolved to the instance's signal path, read at the cycle.
4. **Runs against runs.** `diff` with cause labelling (design versus stimulus).
5. **Interfaces.** `txn` for ready/valid, AXI4-Stream and the register bus, with port
   groups matched by name and role (`*_valid`/`*_ready`/`*_data`, `*_tvalid`/`*_tready`/…).
6. **VHDL.** The same with vhdl-scope's index and GHDL's traces. Done: GHW traces,
   VHDL conditions, enum labels without case, records; vhdl-scope's conditions are text, so
   wave-scope reads each one as an expression over the instance's signals at the cycle.

Done for a first release: on failures made on purpose in open designs (a dropped bit in a
FIR filter, mutants from a mutation tool), an agent with only
wave-scope and slang-scope finds the cause without reading the RTL beyond the lines
wave-scope prints.

## Open

- Phase 3's conditions: decided 2026-12-10, slang-scope stores them (0.3.0, above). Left
  for phase 3: a tree's `unknown` nodes (calls with signal arguments, unpacked struct
  members) leave a branch open, which `why` must say rather than guess. `when`'s own
  evaluator (`expr.py`) could later share `slang_scope.exprtree`'s 4-state rules.
- Build speed (2026-12-17): 2.5M changes of 101 signals (41 MB VCD) build in 2.8 s;
  `when` 0.44 s, `check` 0.6 s, `toggles` over every signal 1.5 s. A build spends 40% in
  SQLite's inserts and 40% in the Python loop. `build --scope` and `--from/--to` index part
  of a trace. Earlier: 13.6 s for 12.4M changes; pywellen alone iterates them in 4 s, so the rest is
  Python per change and SQLite. If real traces need it: per-signal blobs instead of rows,
  or indexing only the signals a query names (pywellen loads signals lazily).
- Long runs: index everything, or only a window around the times asked about. Measure on
  a CPU core's long regression runs before deciding.
- Same net, two ids. Icarus dumps a port and the net it connects to (`tb.sum`,
  `tb.dut.sum`) under separate ids, so a bare `sum` is ambiguous where Verilator's is not.
  The design index (phase 2) can say they are one net.
- Multiple clocks: cycles per domain, with `@T` in one domain's cycles or in time.
- Name: `wave-scope` follows the family; check that it is free on PyPI and GitHub.
