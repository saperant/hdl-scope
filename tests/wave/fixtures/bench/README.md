Two cases of the benchmark (bench/), with their bugs, kept as fixtures:

- fifo: `sv-fifo-write-when-full` (fifo.sv writes on in_valid, not push); a memory with no
  words in the trace (Icarus dumps no arrays).
- arb: `sv-arb-search-from-last` (arb.sv's search starts at last_q); a combinational
  default (`next = '0`) that a loop overrides.

- fifo-pass: the fifo without the bug (`golden-sv-fifo`), the passing run for `why --vs`.

Regenerate with `python bench/make.py OUT` and copy `OUT/<case>/{rtl/*.sv,sim.vcd}`.
