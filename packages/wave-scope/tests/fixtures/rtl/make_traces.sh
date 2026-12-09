#!/bin/sh
# Regenerates icarus.vcd and verilator.fst (run where iverilog and verilator are, e.g. the
# kahuna distrobox). The traces are committed so the tests need no simulator.
set -e
cd "$(dirname "$0")"
work=$(mktemp -d)
iverilog -g2012 -o "$work/sim" tb.sv top.sv acc.sv
(cd "$work" && vvp -n sim >/dev/null)
mv "$work/icarus.vcd" ../icarus.vcd
verilator --cc --exe --build --trace-fst -Wno-fatal --Mdir "$work/obj" --top-module top \
    "$PWD/top.sv" "$PWD/acc.sv" "$PWD/tb_verilator.cpp" -o vtop >/dev/null
(cd "$work" && obj/vtop)
mv "$work/verilator.fst" ../verilator.fst
rm -rf "$work"
