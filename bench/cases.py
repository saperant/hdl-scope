"""The bugs of the benchmark: each one a single edit to a working design.

A case is (name, language, design, file, old text, new text, kind, what the bug is). The old
text occurs once in the file; the bug's line is the first line of the new text. `kind` is a
rough class, for reading the results by class of bug.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    name: str
    lang: str      # sv or vhdl
    design: str    # a directory of designs/<lang>
    file: str
    old: str
    new: str
    kind: str      # handshake, counter, reset, datapath, priority
    about: str


CASES = [
    # ---------------------------------------------------------------- SystemVerilog FIFO
    Case("sv-fifo-full-off-by-one", "sv", "fifo", "fifo.sv",
         "assign in_ready = count_q != DEPTH;", "assign in_ready = count_q <= DEPTH;",
         "counter", "the FIFO takes an item when it is full and overwrites the oldest one"),
    Case("sv-fifo-count-push-pop", "sv", "fifo", "fifo.sv",
         "else if (pop && !push) count_q <= count_q - 1'b1;",
         "else if (pop) count_q <= count_q - 1'b1;",
         "counter", "a push and a pop in the same cycle decrement the count"),
    Case("sv-fifo-pop-on-stall", "sv", "fifo", "fifo.sv",
         "if (pop) rd_ptr_q <= rd_ptr_q + 1'b1;",
         "if (out_valid) rd_ptr_q <= rd_ptr_q + 1'b1;",
         "handshake", "the read pointer moves while the sink stalls"),
    Case("sv-fifo-write-when-full", "sv", "fifo", "fifo.sv",
         "if (push) begin", "if (in_valid) begin",
         "handshake", "an item is written while the FIFO is full"),
    Case("sv-fifo-source-skips", "sv", "fifo", "top.sv",
         "if (in_valid && in_ready) src_q <= src_q + 8'd1;",
         "if (in_valid) src_q <= src_q + 8'd1;",
         "handshake", "the source moves on to the next item while the FIFO is full"),
    # --------------------------------------------------------- SystemVerilog accumulator
    Case("sv-acc-no-clear", "sv", "acc", "acc.sv",
         "acc_q <= (state_q == IDLE ? '0 : acc_q) + in_data;",
         "acc_q <= acc_q + in_data;",
         "reset", "the sum is not cleared at the start of a group"),
    Case("sv-acc-emit-ignores-ready", "sv", "acc", "acc.sv",
         "EMIT: if (out_ready) state_q <= IDLE;", "EMIT: state_q <= IDLE;",
         "handshake", "the sum is dropped when the sink stalls"),
    Case("sv-acc-ready-in-emit", "sv", "acc", "acc.sv",
         "assign in_ready = state_q != EMIT;", "assign in_ready = 1'b1;",
         "handshake", "an item is accepted, and lost, while the sum waits to go out"),
    Case("sv-acc-or-not-add", "sv", "acc", "acc.sv",
         "acc_q <= (state_q == IDLE ? '0 : acc_q) + in_data;",
         "acc_q <= (state_q == IDLE ? '0 : acc_q) | in_data;",
         "datapath", "the items are ORed instead of added"),
    # ------------------------------------------------------------- SystemVerilog arbiter
    Case("sv-arb-hold-any-request", "sv", "arb", "arb.sv",
         "if (gnt_q != '0 && (req & gnt_q) != '0) next = gnt_q;  // hold",
         "if (gnt_q != '0 && req != '0) next = gnt_q;  // hold",
         "priority", "the grant is held while anyone requests, not only its owner"),
    Case("sv-arb-search-from-last", "sv", "arb", "arb.sv",
         "for (int k = 1; k <= N; k++)", "for (int k = 0; k < N; k++)",
         "priority", "the search starts at the last winner instead of the one after it"),
    Case("sv-arb-reset-last", "sv", "arb", "arb.sv",
         "last_q <= N - 1;", "last_q <= 0;",
         "reset", "after reset the round starts at requester 1 instead of 0"),
    # ------------------------------------------------------------------------ VHDL FIFO
    Case("vhdl-fifo-count-push-pop", "vhdl", "fifo", "fifo.vhd",
         "elsif pop = '1' and push = '0' then", "elsif pop = '1' then",
         "counter", "a push and a pop in the same cycle decrement the count"),
    Case("vhdl-fifo-pop-on-stall", "vhdl", "fifo", "fifo.vhd",
         "if pop = '1' then\n                    rd_ptr_q",
         "if out_valid_i = '1' then\n                    rd_ptr_q",
         "handshake", "the read pointer moves while the sink stalls"),
    Case("vhdl-fifo-write-when-full", "vhdl", "fifo", "fifo.vhd",
         "if push = '1' then\n                    mem(wr_ptr_q)",
         "if in_valid = '1' then\n                    mem(wr_ptr_q)",
         "handshake", "an item is written while the FIFO is full"),
    # ----------------------------------------------------------------- VHDL accumulator
    Case("vhdl-acc-no-clear", "vhdl", "acc", "acc.vhd",
         "acc_q <= unsigned(in_data);", "acc_q <= acc_q + unsigned(in_data);",
         "reset", "the sum is not cleared at the start of a group"),
    Case("vhdl-acc-emit-ignores-ready", "vhdl", "acc", "acc.vhd",
         "if out_ready = '1' then\n                            state_q <= IDLE;",
         "if true then\n                            state_q <= IDLE;",
         "handshake", "the sum is dropped when the sink stalls"),
    Case("vhdl-acc-ready-in-emit", "vhdl", "acc", "acc.vhd",
         "in_ready <= '0' when state_q = EMIT else '1';", "in_ready <= '1';",
         "handshake", "an item is accepted, and lost, while the sum waits to go out"),
]
