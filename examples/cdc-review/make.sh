#!/bin/sh
# Simulates the design (Icarus Verilog), indexes it and the run, and makes the report.
# The trace is committed, so only the last steps need hdl-scope.
set -e
cd "$(dirname "$0")"
if command -v iverilog >/dev/null; then
    work=$(mktemp -d)
    iverilog -g2012 -o "$work/sim" rtl/tb.sv rtl/evt_cdc.sv
    (cd "$work" && vvp -n sim >/dev/null) && mv "$work/run.vcd" run.vcd
    rm -rf "$work"
fi
hdl-scope sv build --top evt_cdc rtl/evt_cdc.sv
hdl-scope wave build --trace run.vcd --clock clk_bus --index .slang-scope/index.db
hdl-scope report report.md -o report.pdf
