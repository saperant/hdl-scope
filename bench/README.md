# Benchmark: does `why` lead to the bug?

Generated bugs in small designs, each with a self-checking testbench that fails. A scorer
starts from the failure the testbench reports and follows `hdl-scope why` back through the
design and the trace, the way an agent would. It records whether the walk reaches the
line with the bug, and how many `why` calls that takes. Its misses show what the tool
needs next.

```
python bench/make.py /tmp/bench           # needs iverilog/vvp, and GHDL for the VHDL cases
python bench/score.py /tmp/bench --depth 6
```

## What is in it

- `designs/`: five designs, `sv/{acc,fifo,arb}` and `vhdl/{acc,fifo}`. Each has a
  testbench with a reference model that prints
  `FAIL time=<ps> signal=top.X expected=E got=G` at the first wrong output. All of them
  pass without a bug.
- `cases.py`: 18 bugs (12 SV, 6 VHDL), each one edit to one line: a wrong handshake
  condition, an off-by-one count, a missing reset, a wrong operator, a wrong priority
  search. `make.py` applies each bug, runs the simulation, checks that the testbench
  fails, and indexes the design and the trace. It also keeps a run without the bug for
  each design (`golden-LANG-DESIGN`).
- `score.py`: two walks from the failing signal and time.
  - **blind**: every signal the active assignment read, breadth first.
  - **guided**: only the signals whose value differs from the run without the bug at the
    same cycle, which is what comparing against a passing run tells an agent.
  - **vs**: one `why SIG @T --vs PASS` call against the run without the bug. It starts
    where the runs first differ and follows the inputs that differ; it is found when it
    ends at the bug's line.

  A case is **exact** when the walk visits the bug's line as the active assignment, and
  **near** when it visits an assignment up to three lines below it, under the condition the
  bug changed.

## Results

| | blind | guided | vs |
|---|---|---|---|
| First run | 9 of 18 found, 18.7 calls | 7 of 18 found, 5.3 calls | (not yet) |
| Now | **17 of 18** found, 12.9 calls | **15 of 18** found, 6.3 calls | **18 of 18** found, 1 call |

What the first run showed, and what was fixed:

- **VHDL traces end before the failing check.** GHDL stops at `std.env.finish`, before the
  edge whose check failed, so every VHDL `why` said "after the end of the trace". A time up
  to one clock period past the end now means the last cycle.
- **Part-select reads had no value.** A read like `tick_q[2:0]` is now taken from the
  trace's own select of `tick_q`.
- **Memories are not in the trace.** Icarus dumps no arrays, and GHW names a word
  `mem.[2]`. A read like `out_data = mem[rd_ptr_q]` now names the word read at that cycle
  and its index (`reads @17: mem[2] = 0xb, rd_ptr_q = 0x2`). `why top.u.mem[2] @N` then
  finds the edge that last wrote that word, with its conditions, its index and the value
  it stored. In VHDL the index signal of `mem(rd_ptr_q)` was missing from the reads too.
  All of this fixed 6 cases.
- **Defaults in combinational blocks.** In `next = '0;` followed by a loop that sets one
  bit, `why` picked the default because its conditions held, and the loop's condition
  `next == '0` read the block's final value (wrong). Now a constant the signal does not
  hold is marked `overridden`, and a condition that reads the block's own output is
  `unknown`, so the loop's assignment comes first (`<?`, open). This fixed the 2 arbiter
  cases.

## What the walks from the failure miss

- **A count that goes wrong long before the failure** (`*-fifo-count-push-pop`). A push
  and a pop in the same cycle decrement the count, and the data only goes wrong several
  transfers later. The blind walk gets there in 58 calls for SV and not at all for VHDL.
  The guided walk loses the trail because after the first divergence the two runs are no
  longer aligned cycle by cycle. `why --vs` was built for this: it compares the runs only
  up to where they first part, where they are still aligned, and finds both in one call
  (`count_q first differs @3 ... the runs part here, in the logic of fifo.sv:36`).
- Without a passing run, the blind walk is what an agent has. A design invariant
  ("count equals pushes minus pops", `wave check`) would catch the count bug at its cycle.

Next for the benchmark: bigger designs (a pipeline with a stall, an FSM with a timeout, a
CDC handshake) and bugs with no passing run, so the walks from the failure keep improving.

Results are from this container's iverilog 12 and GHDL 6.1.0 (mcode).
