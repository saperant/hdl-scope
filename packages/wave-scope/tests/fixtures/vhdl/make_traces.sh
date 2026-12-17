#!/bin/sh
# Regenerates ghdl.ghw and ghdl.vcd from the VHDL twin of the fixture design (any GHDL).
set -e
cd "$(dirname "$0")"
here=$PWD
work=$(mktemp -d)
cd "$work"
ghdl -a --std=08 "$here/acc.vhd" "$here/top.vhd" "$here/tb.vhd"
ghdl -e --std=08 tb
ghdl -r --std=08 tb --wave=ghdl.ghw --vcd=ghdl.vcd --stop-time=700ns >/dev/null 2>&1
mv ghdl.ghw ghdl.vcd "$here/.."
rm -rf "$work"
