---
name: wave-scope
description: Ask questions of a simulation trace (VCD, FST or GHDL's GHW) instead of opening a waveform viewer or adding $display. Use when a simulation or test failed and you need a signal's value at a cycle, its history, or the cycles where a condition held.
---

# wave-scope

`wave-scope` indexes a VCD, FST or GHW trace once and answers each question in a few lines. A
waveform viewer is no use to you. Re-running a simulation with prints costs a run per
guess. The trace already has every value at every time.

## Start

```
wave-scope build --trace sim/dump.fst        # writes .wave-scope/trace.db
wave-scope status                            # the clock it picked, cycles, period
```

Check the clock and the reset in `status`. Run `wave-scope xcheck` once: x or z after
reset (a register without a reset, an undriven input) is often the bug itself.

`status` lists the other clocks: count in one with `--domain SIG` on any command, or name
one of its cycles as `@SIG:N`. To change the default clock:
`wave-scope rebuild --clock top.sys_clk`. After the simulation runs again, use `rebuild`.

## Places: cycles and times

`@N` is cycle N: what rising edge N+1 samples. A register loaded at edge N shows its new
value at `@N`, and the values that loaded it are at the cycle before. `@reset` is the first
cycle out of reset (`@reset+3`, `--in @reset..`). `@125ns` is a time. A failing
test usually reports a time, so convert with `value @125ns SIG`, which shows `since @N`.
A checker that samples at a clock edge reports the edge's time: then `value` adds the line
`@125ns is rising edge 12: a check at that edge saw @11 = ...`. The bad value is at @11.

## With the design: why

For VHDL, dump GHW (`--wave=run.ghw`), not VCD (GHDL's VCD drops enums and records), and
build with vhdl-scope's index the same way. Conditions may be written in VHDL
(`"state_q = EMIT and valid = '1'"`), and enum labels match without case.

If the project has a slang-scope index, build with it: `wave-scope build --trace T --index
.slang-scope/index.db`. Then `why SIG @N` names the assignment that drove the value, the
branch taken and what it read, and `why-not SIG == V @N` the condition that kept the
value you expected from being assigned. Follow the `reads` one step back with another
`why`, or `--depth 2`. This replaces most of the loop below. Building with the index also
gives a VCD enum labels, port directions and signedness.

## The loop for a failure

1. Find where the bad value first appeared: `changes SIG` (folded counters make long
   histories short), or `when 'SIG != 8'h3c' --first 1`. When the testbench has its own
   reference model in the trace, compare them: `when 'tb.y != tb.exp_y' --first 1`. When
   the bad value is x, start with `xcheck`: the earliest x is usually the cause of the rest.
2. Look at its inputs one cycle earlier: if it changed at `@12`, `value @11 a b c`, or
   the cycles around it as a table: `show @8..12 SIG a b c` (a row per cycle).
   With slang-scope, `slang-scope
   drivers SIG` or `fanin SIG` says which signals those are.
3. Look at the block as a whole: `ports u_fir @1041` gives every port of the instance and
   its value; `scopes` lists the instances.
4. Check the protocol around it: `when 'valid && !ready'`, `when 'state_q == 2' --in @A..B`.
5. A value per cycle hides what happens between edges. If a signal seems to change for no
   reason, or a pulse is missing, `glitches SIG` lists cycles where it changed more than
   once, and pulses the clock never sampled.
6. Repeat one step back until a value is wrong for a reason you can see in the RTL.

## Names and conditions

A name is a full path, a unique tail (`u_acc.acc_q`) or a wildcard; `bus[7:4]` selects bits.
An ambiguous name lists its candidates. Pick one, or use `signals PATTERN`. Conditions are
Verilog expressions with Verilog's widths (`=== << ?: {a,b} &bus`, `8'h2a`, `4'b10x1`, `'x`),
and functions over cycles: `when '$rose(out_valid)'`, `$past(x, 2) != x`, `$stable`,
`$fell`, `$changed`. Quote them for the shell. Comparisons with x or z bits are unknown, and
`when` says for how long; `when 'sig === 'x'` or `'$isunknown(sig)'` finds them. Treat that
as a finding, not noise: a register without a reset, or an input never driven. Enum labels
print beside the number when the trace has them (FST, or a VCD built with `--index`), and
conditions take them (`state_q == EMIT`). Signed signals (known from `--index`, or integer
types) compare signed and print negative with `--radix dec`.

`--fail` makes `check`, `xcheck`, `diff` and `txn` exit 3 when they find something, for CI.

`--json` on every command gives records; `--envelope` wraps them with the version, the command, the exit status and any error, as JSON on stdout. `--radix dec|bin` changes how vectors print.

## Against a passing run

With a passing run of the same test (an older commit, another seed that passes), `diff
pass.fst` gives the first cycle where the runs differ and every signal's first difference,
and says whether an input differs first (a stimulus difference) or the design does. Start
the loop above from that cycle.

## Interfaces

`txn` lists the handshake interfaces it finds by name (valid/ready, vld/rdy, req/gnt,
valid_i/ready_o); `txn u_fir.in` prints each transfer, numbered `#N` from the start of the
trace, with its data and how long it waited, then the throughput and stalls, and `rule`
lines where the protocol broke (valid dropped, or data changed, while stalled). `txn u_fir.in
--to u_fir.out` gives the latency from each input (packet, when only the input has `last`)
to the output it pairs with, by id when both carry one (AXI ar/r). A scoreboard mismatch on
item N is transfer `#N` here; `--expect FILE` (a transfer a line) compares them all. Name
odd interfaces yourself: `--valid SIG --ready SIG --data SIG`. On AXI, `txn s_axi_r --bursts` lists
the bursts with their beats, id and response (SLVERR, DECERR), and `txn s_axi_ar --to
s_axi_r` pairs each read with its burst by id and flags a burst whose beats disagree with
`arlen`.

## Checking a hypothesis

`check` tests a rule over the whole run instead of one cycle at a time: `check 'in_valid &&
!in_ready |=> in_valid'` (valid held while stalled), `check 'req |-> ##[1:4] ack'`,
`check 'disable iff (flush) a |-> b'`. A property without `|->` is an invariant. It prints
the attempts, the passes and the first failures with their cycles; failures are where to
look next.

## Coverage from a run

`cover state_q` gives the values (enum states) a signal took, cycles in each, transitions,
and the states and transitions never reached. `toggles u_core` lists signals that never
changed and bits that never rose or fell, from `@reset` on. Use them to ask whether a test
exercised what it claims to.

## Handing over to a person

`export SIG... @A..B --gtkw view.gtkw --marker @T` writes a GTKWave save file with the
signals you found and a marker at the cycle; `--vcd small.vcd` a VCD of only those
signals and that range, for a bug report; `--csv` a table.

## Diagrams and reports

`export SIG... @A..B --marker @T --wavedrom fig.svg` draws a timing diagram of the cycles
you found (`--wavedrom -` prints WaveDrom JSON); `diff pass.vcd SIG... --wavedrom fig.svg`
draws both runs lane under lane with the differences red; `bits SIG @T --vs pass.vcd`
says which fields of a register differ between the runs (fields from a packed struct in the
design index, or `--fields mode:3:1,en:0`), `--wavedrom` draws the register map. To hand a
root cause to a person, write it up as Markdown with these commands in `hdl-scope` blocks
and run `hdl-scope report bug.md`: a PDF with the diagrams made from the trace (the
hdl-scope-report skill says how).
