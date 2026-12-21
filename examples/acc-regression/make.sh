#!/bin/sh
# Simulates the good and the buggy design (Icarus Verilog), indexes both runs and the design,
# and makes the report. The traces are committed, so only the last steps need hdl-scope.
set -e
cd "$(dirname "$0")"
if command -v iverilog >/dev/null; then
    work=$(mktemp -d)
    iverilog -g2012 -o "$work/sim" rtl/tb.sv rtl/top.sv rtl/acc.sv
    (cd "$work" && vvp -n sim >/dev/null) && mv "$work/icarus.vcd" good.vcd
    iverilog -g2012 -DMUTANT -o "$work/sim" rtl/tb.sv rtl/top.sv rtl/acc.sv
    (cd "$work" && vvp -n sim >/dev/null) && mv "$work/icarus.vcd" bad.vcd
    rm -rf "$work"
fi
hdl-scope sv build --top top -DMUTANT rtl/top.sv rtl/acc.sv
hdl-scope wave build --trace bad.vcd --index .slang-scope/index.db
hdl-scope report report.md -o report.pdf
