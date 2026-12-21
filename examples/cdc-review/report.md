---
title: Clock domain crossings in evt_cdc
subtitle: two unsafe crossings from clk_fast into clk_bus, one correct synchronizer
author: hdl-scope agent review
date: 2026-12-21
status: open
severity: high
design: rtl/evt_cdc.sv
trace: run.vcd
---

## Summary

`evt_cdc` counts events in `clk_fast` (250 MHz) and reports the count in `clk_bus`
(about 71 MHz). The two clocks are unrelated. Of the three registers that take data from
the other clock:

| register | from | kind | verdict |
| --- | --- | --- | --- |
| `count_q[7:0]` | `cnt_q` (clk_fast) | 1-flop, multi-bit | **bug**: an 8-bit binary count sampled directly |
| `ovf_bus_q` | `ovf_q` (clk_fast) | logic | **bug**: no synchronizer, and gated with a clk_bus signal first |
| `clr_meta_q` | `clear_q` (clk_bus) | sync | correct two-flop synchronizer |

The simulation passes: RTL simulation has no metastability and samples every bit of a
bus at the same instant. In silicon, `count_o` can show values the counter never held.

## What crosses

```hdl-scope
sv cdc
```

```hdl-scope caption="The crossings that are not synchronized: source registers in clk_fast (blue), the registers that sample them in clk_bus (orange)"
sv cdc --unsynced --wavedrom -
```

For comparison, the clear request is brought into `clk_fast` the right way: one bit,
straight from a register, through two flops of the destination clock.

```hdl-scope caption="clear_q into clk_fast: a two-flop synchronizer"
sv schematic evt_cdc.clr_sync_q --depth 2 --wavedrom -
```

## Why count_q is wrong

`cnt_q` is a binary counter: going from 0x0f to 0x10 changes five bits at once. A
`clk_bus` edge that falls in the few picoseconds while those bits settle can capture any
mix of old and new bits. The run shows the clock edges land close to `cnt_q`'s changes:

```hdl-scope caption="The counter and its copy in clk_bus, in cycles of clk_fast (@33: cnt_q steps 0x0f to 0x10, five bits change)"
wave export clk_bus evt_i cnt_q count_q @26..42 --domain clk_fast --marker @33 --wavedrom -
```

What the bus side can see if its edge lands inside that transition (drawn by hand: this
does not happen in RTL simulation):

```wavedrom caption="A capture during the 0x0f to 0x10 transition: each bit settles at its own time"
{ signal: [
  { name: "clk_fast", wave: "p...." },
  { name: "cnt_q",    wave: "=.=..", data: ["0x0f", "0x10"] },
  { name: "clk_bus",  wave: "0.1.0", node: "..a.." },
  { name: "count_q",  wave: "=.9..", data: ["0x0e", "0x1f ?"], node: "..b.." }
 ],
 edge: ["a-b metastable window"],
 foot: { text: "bit 4 rose, bits 3..0 have not fallen yet: 0x1f is read" } }
```

## Why ovf_bus_q is wrong

```hdl-scope
sv schematic evt_cdc.ovf_bus_q --depth 2
```

`ovf_q` goes through an AND with `~clear_q` before its first `clk_bus` flop, and there is
no second flop: a glitch on the AND output, or a metastable first flop, reaches
`overflow_o` directly.

## Fix

- `count_q`: count in Gray code (one bit changes per step) and synchronize it with two
  `clk_bus` flops, or move the count with a request / acknowledge handshake.
- `ovf_bus_q`: synchronize `ovf_q` alone with two `clk_bus` flops, then gate with
  `clear_q`.
- Run `hdl-scope sv cdc --unsynced --fail` in CI so that a new crossing fails the build.
