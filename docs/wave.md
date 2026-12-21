# wave-scope

Questions about simulation traces (VCD, FST, GHW), answered in a few grep-style lines, for AI
agents and for people in a terminal. It is a sibling of
[slang-scope](sv.md) and
[vhdl-scope](vhdl.md). They say what *can* drive a signal;
wave-scope says what a signal *did* in a run. The goal ([wave-plan.md](wave-plan.md)) is to answer "why does this
signal have this value at this cycle", joining the trace with the scope tools' elaborated
design.

Status: wave-plan.md's phases 1 to 6: the trace index, the queries on values, the join with
the elaborated design (`why`, `why-not`, `unmatched`) from slang-scope (SystemVerilog) or
vhdl-scope (VHDL), `diff` between runs and `txn` on interfaces.

## VHDL

Dump GHDL's run as GHW (`ghdl -r tb --wave=run.ghw`) or FST: GHDL's VCD leaves out enums
and records, and `build` says which signals it lost. Enum labels match without case
(`state_q == EMIT` finds `emit`), records are their fields (`req.valid`), and conditions may
be written in VHDL: `when "state_q = EMIT and out_ready = '1'"`, `tick_q(2 downto 0) /=
"111"`, `x"1f"`, `rising_edge(v)`. With vhdl-scope's index (`vhdl-scope build --top top
...`, then `wave-scope build --trace run.ghw --index .vhdl-scope/index.db`), `why` and `why-not` work as for SystemVerilog: the
process and the assignment, each `if` / `case` level evaluated from the trace with the
values it read.

```
$ wave-scope build --trace verilator.fst
indexed 26 names of 13 signals, 455 changes from verilator.fst into .wave-scope/trace.db in 0.0s; 62 cycles of TOP.clk

$ wave-scope value @12 acc_q state_q cnt_q
TOP.top.u_acc.acc_q = 0x1a @12 (since @12; before 0x12)
TOP.top.u_acc.state_q = 0x2 @12 (since @12; before 0x1)
TOP.top.cnt_q = 0x9 @12 (since @12; before 0x8)

$ wave-scope changes tick_q @14..40
       @14  0xd  (145ns)
       @15  0xe  (155ns)
       @16  0xf  (165ns)
   @17..32  0x0 .. 0xf (+1 every 1 cycle, 16 changes)
   @33..40  0x0 .. 0x7 (+1 every 1 cycle, 8 changes)

$ wave-scope show @4..8 in_valid in_ready state_q acc_q
cycle  in_valid  in_ready  state_q  acc_q
   @4  1         1         SUM      0x6
   @5  1         0         EMIT     0xa
   @6  1         0         EMIT     0xa
   @7  1         1         IDLE     0xa
   @8  0         1         SUM      0x5

$ wave-scope when 'out_valid && !out_ready'
@5
@29
@53
3 runs, 3 cycles in all
```

## Why

With slang-scope's index of the design (`slang-scope build -f files.f --top top`, then
`wave-scope build --trace T --index .slang-scope/index.db`), `why` says which assignment
drove a value, which if / case branch was taken, and what it read, evaluated from the trace.
The index also gives a VCD what it lacks: enum labels (`when 'state_q == EMIT'`), port
directions (`ports`) and which signals are signed (compared and printed with `--radix dec`
as signed).

```
$ wave-scope why u_acc.acc_q @12
top.u_acc.acc_q = 0x1a @12 (since @12; before 0x12)
  <- always_ff posedge clk @11, rtl/acc.sv:32: acc_q <= (state_q == IDLE ? '0 : acc_q) + in_data;  [taken]
       else of if (rst): true  (rst = 0)
       case (state_q) IDLE, SUM: true  (state_q = SUM (0x1))
       if (in_valid): true  (in_valid = 1)
       reads @11: acc_q = 0x12, in_data = 0x8
  (1 assignment not taken; --all lists them)

$ wave-scope why-not state_q == IDLE @6
...
  -- always_ff posedge clk @5, rtl/acc.sv:36: EMIT: if (out_ready) state_q <= IDLE;  [not taken]  (assigns IDLE)
       else of if (rst): true  (rst = 0)
       case (state_q) EMIT: true  (state_q = EMIT (0x2))
       if (out_ready): false  (out_ready = 0)
```

A register's value at `@N` is explained by the edge that loaded it, from the values of the
cycle before (a reset at time 0 by what the first edge samples, `before @0`); a
combinational one from the same cycle; port connections are followed through. `why-not`
lists the assignments that would give the value first. `--depth N` walks further back through the taken assignment's inputs. `unmatched`
lists design signals missing from the trace and the reverse.

With a passing run (`--vs PASS`, a trace or its index), `why` starts where the signal
first differs from it instead of at the cycle asked, and follows the inputs that differ.
At each step the two runs agree on everything earlier, so the inputs are compared value
for value; one that differs is followed to its own first difference. The walk ends at an
assignment whose inputs are the same in both runs: there the runs part, in its logic or in
the branch it took (or at an input of the design, a stimulus difference).

```
$ wave-scope why top.data @17 --vs pass.vcd
top.data first differs @15: 0xb / 0x7 (passing)
...
top.u_fifo.mem[2] first differs @15: 0xb / 0x7 (passing)
  <- always_ff @14, rtl/fifo.sv:31: mem[wr_ptr_q] <= in_data;
     same in both @14: wr_ptr_q = 0x2, in_data = 0xb, rst = 0, in_valid = 1
  every input is the same in both runs: the runs part here, in the logic of rtl/fifo.sv:31 (or the branch it took)
     rtl/fifo.sv:31 under if (in_valid): true
```

The passing run can be of other RTL (the commit before a regression): its trace index
names its own design index, or give it with `--vs-design`.

A memory needs no words in the trace (Icarus dumps no arrays): a read like
`out_data = mem[rd_ptr_q]` is followed to the word the index names at that cycle
(`reads @17: mem[2] = 0xb, rd_ptr_q = 0x2`), and `why top.u_fifo.mem[2] @17` finds the
edge that last wrote that word, with its conditions and what it stored. In a combinational
block a default that a later assignment overrides (`next = '0;` and then a loop that sets a
bit) is marked `overridden` when the signal does not have the value it assigns, and a
condition that reads the block's own output is `unknown` (it reads the value so far in the
block, which the trace does not show).

## Cycles and times

The build picks a clock: the clock-like signal with the most rising edges, or `--clock SIG`.
**`@N` is cycle N: the values that rising edge N+1 samples**, so a register loaded at edge N
shows its new value at `@N`, and the inputs that loaded it are at the cycle before.
The build also finds the reset (a 1-bit signal named like one that starts asserted and is
released, or `--reset SIG`): `@reset` is the first cycle out of reset, and `@reset+N`,
`@reset-N` count from it. Every clock found is indexed, on both edges: `@clk_b:N` is
cycle N of another clock, `--domain clk_b` (or `clk_b:neg`) counts every `@N` and every
cycle of a command in that clock, and `build --edge neg` makes falling edges the cycles.
A clock is a 1-bit signal named like one whose rising edges are mostly one period apart,
other gaps whole periods (a gated clock); with none named so, any such signal. A time with a unit
(`@125ns`, `@1.5us`) is the value at that instant, after every change at it. Without a clock,
`@N` is the trace's ticks; `@Nt` is always ticks (the only unit of a trace without
`$timescale`). Ranges are `@A..B`, and either end may be left out.

## Commands

| Command | Answers |
|---|---|
| `build --trace FILE [--clock SIG] [--reset SIG] [--edge neg]` | index a VCD or FST into `.wave-scope/trace.db` |
| `build ... --scope SCOPE --from TIME --to TIME` | index only some scopes (clocks and resets kept) or a window of time (cycles count from its start) |
| `rebuild` | the same again, after a new simulation run (keeps the options) |
| `status` | the trace, the clock and period, other clocks, the reset, whether the trace changed since |
| `signals [PATTERN]` | names in the trace |
| `scopes [PATTERN]` | the instance tree, with how many signals and parameters each holds |
| `ports INST [@T]` | an instance's ports, their directions and values, and its parameters |
| `value @T SIG...` | the value, since when, and the value before |
| `changes SIG [@A..B]` | every change; counters and toggles folded into one line (`--no-fold`) |
| `show SIG... [@A..B]` | a table: a row per cycle, a column per signal; repeated rows folded (`--no-fold`) |
| `xcheck [PATTERN] [--in @A..B] [--exclude PAT]` | signals with x or z bits, from `@reset` on: first cycle, how long, how many runs |
| `check PROP [--in @A..B] [--first N]` | a temporal property at every cycle (`req \|-> ##[1:4] ack`, `\|=>`, `disable iff`): attempts, passes, failures |
| `txn [IFACE] [@A..B] [--to IFACE] [--expect FILE] [--bursts]` | interfaces found (`x_valid`/`x_ready`, `vld`/`rdy`, `req`/`gnt`, `valid_i`/`ready_o`, AXI-Stream `tvalid`; or `--valid --ready --data`); transfers numbered `#N` with their data and waits; throughput, stalls, packets; protocol breaks (valid dropped or data changed while stalled); `--to`: latency to another interface, paired by id when both have one; `--expect`: compare with the expected transfers; `--bursts`: a line per burst (beats, id, response); AXI `ar --to r` checks each burst's beats against `arlen` and flags error responses |
| `diff OTHER [SIG...] [--first]` | this run against another trace or index: the first cycle they differ, every signal's first difference, and whether an input (stimulus) or the design differs first |
| `export SIG... [@A..B] --csv F --vcd F --gtkw F [--marker @T]` | a CSV with a row per cycle, a smaller VCD of those signals, a GTKWave save file with them and a marker |
| `export SIG... @A..B --wavedrom F [--marker @T] [--title T]` | a WaveDrom timing diagram: the clock and a lane per signal, a column per cycle (up to 96), enum labels, a line at the marker; `F.json` WaveJSON, `F.svg` drawn, `-` printed |
| `diff OTHER [SIG...] --wavedrom F [--window @A..B]` | each signal in both runs, lane under lane, the cycles where the other run differs in red and a line at the first difference (default window: 4 cycles before it to 8 after) |
| `bits SIG @T [--vs OTHER] [--fields SPEC]` | a register's bit fields at a cycle; with `--vs`, the value in both runs and which fields differ. Fields are the members of a packed struct (from the design index), `--fields mode:3:1,en:0`, or else runs of equal and differing bits; `--wavedrom F` draws the register map |
| `why SIG @T [--depth N]` | the assignment that drove the value, the branch taken, the values read (with slang-scope) |
| `why-not SIG == V @T` | every assignment of the signal and the condition that was false |
| `unmatched` | design signals not in the trace, trace signals not in the design |
| `cover SIG [@A..B]` | values a signal took, cycles in each, transitions; enum states and transitions never reached |
| `toggles [PATTERN] [--in @A..B]` | signals that never changed, and bits that never rose or never fell |
| `glitches [PATTERN] [--in @A..B]` | signals that change more than once within a cycle, and pulses the clock does not see |
| `when COND [--in @A..B] [--first N]` | the cycles where a condition holds, as runs |

A name is a full path, a unique tail of one (`u_acc.acc_q`, `acc_q`) or a wildcard; a bit
select is taken too (`tick_q[2:0]`). An ambiguous name is an error that lists what it could
mean. Conditions are Verilog expressions with Verilog's precedence, widths and 4-state rules:
every binary operator (`=== !==` and shifts included), unary reductions (`&bus`), `?:`,
concatenation and replication (`{a, b}`, `{4{a}}`), numbers as `42`, `0x2a`, `8'h2a`,
`4'b10x1`, `'x`. An 8-bit `a + b` wraps only where its context is 8 bits wide; an unsized
decimal is 32 bits and signed. Functions: `$signed $unsigned $isunknown $onehot $onehot0
$countones`, and over cycles `$past(e[, n]) $rose $fell $stable $changed`. A value with x
or z bits makes a comparison unknown (unless known bits already differ), which neither holds
nor is hidden: `when` reports how long the condition was unknown; `===` and `$isunknown`
find x. Every command takes `--json` (its records) or `--envelope` (one object: tool version, command, exit status, findings, error, records and the text lines). With `--fail` a command exits with status 3 when it has findings: failed
checks (`check`, `--strict` also fails attempts still open at the end), signals with x
(`xcheck`), differences (`diff`), glitches (`glitches`): a CI job can run them as tests.

A signal with an enum type in the trace (FST from Verilator carries enum tables; VCD has
none) prints its label beside the number (`state_q = EMIT (0x2)`), and a condition can name a
label (`when 'state_q == EMIT'`).

## Diagrams

`export --wavedrom`, `diff --wavedrom` and `bits --wavedrom` write
[WaveDrom](https://wavedrom.com) diagrams: WaveJSON (`F.json`, or `-` to print it), which
the WaveDrom editor and the WaveDrom plugins of Sphinx, AsciiDoctor and MkDocs draw, or a
finished picture (`F.svg`), drawn by hdl-scope itself with nothing else installed.
`hdl-scope report` runs these commands from a Markdown write-up and makes a PDF; see
[report.md](report.md).

```
$ wave-scope export in_valid in_ready state_q acc_q @6..14 --marker @11 --wavedrom fig.svg
wrote fig.svg: a WaveDrom signal diagram
$ wave-scope bits acc_q @11 --vs good.vcd
tb.dut.u_acc.acc_q @11 = 0x10 (8 bits) in bad.vcd; 0x12 in good.vcd
  field          bits      bad.vcd    good.vcd
  -              [7:2]     0x4        0x4
  -              [1]       0          1           differs
  -              [0]       0          0
1 of 3 fields differ
```

## From Python

```python
import wave_scope
run = wave_scope.open("sim/dump.fst")         # indexes it, or reuses a fresh index
run.value("u_acc.acc_q", "@12")               # {'signal': ..., 'value': 26, 'since': ...}
run.when("out_valid && !out_ready")           # [{'from': 5, 'to': 5}, ...]
run.check("req |-> ##[1:4] ack")["failures"]
run.hint("@125ns", ["u_acc.acc_q"])           # wave-scope lines for a failure report
```

Every method returns the records `--json` prints. A trace's index goes to a `.wave-scope`
folder beside it (or `index_dir=`, or `$WAVE_SCOPE_CACHE`), named by a hash of the trace's
path, so the `dump.vcd` of every run folder gets its own and parallel jobs are safe; errors
are `wave_scope.Error` (`BuildError`, `QueryError`). `run.sampled_cycle(get_sim_time("ps"),
"ps")` gives the cycle a check at that time saw. A cocotb test or a scoreboard can put
`hint`'s lines in its failure message, so whoever reads it (an agent or a person) starts
from the right cycle.

## Install and test

```
uv sync
uv run wave-scope --help        # or: uv run hdl-scope wave --help
uv run pytest tests/wave
```

The traces in `tests/wave/fixtures` come from the RTL beside them, simulated with Icarus Verilog
(VCD) and Verilator (FST); `icarus_mutant.vcd` (a design bug) and `icarus_late_reset.vcd`
(a stimulus difference) are for `diff`, and the small hand-written VCDs for reset, x,
clocks and glitches. `tests/wave/fixtures/rtl/make_traces.sh` regenerates them where both
simulators are installed. The tests check every value and every `when` against pywellen
read directly, cycle by cycle, on both traces.

Traces are read with [wellen](https://github.com/ekiwi/wellen) (pywellen, BSD-3-Clause).
