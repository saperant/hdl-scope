---
title: Sum is short by 2 after item 7
subtitle: regression in u_acc: bit 1 of an input item is dropped
author: hdl-scope agent triage
date: 2026-12-21
status: open
severity: high
design: rtl/top.sv, rtl/acc.sv (built with -DMUTANT)
trace: bad.vcd against good.vcd
---

## Summary

The scoreboard saw `sum = 0x18` where the reference model expects `0x1a` for the
packet 5, 6, 7, 8. Comparing the failing run (`bad.vcd`) with the last good one
(`good.vcd`) cycle by cycle, the first difference is the accumulator `u_acc.acc_q` at
**@11**, one cycle after the item `in_data = 7` was accepted. No input of the design
differs, so the stimulus is the same and the difference starts in the design.

Root cause: `rtl/acc.sv:29` masks bit 1 of the item when it equals 7
(`in_data & ~8'd2`), so 7 is summed as 5.

## Where the runs part

```hdl-scope
wave diff good.vcd
```

```hdl-scope caption="The accumulator in both runs: red where the failing run differs. The line marks the first difference."
wave diff good.vcd acc_q sum --wavedrom -
```

## Which bits differ

At the first difference only bit 1 is wrong: the item 7 (`0b111`) was added as
`0b101`.

```hdl-scope caption="u_acc.acc_q @11, failing run against the good one: bit 1 differs"
wave bits acc_q @11 --vs good.vcd --wavedrom -
wave bits acc_q @11 --vs good.vcd
```

## The cycles around it

```hdl-scope caption="The input handshake and the accumulator around the failure (@11 marked)"
wave export in_valid in_ready in_data in_last state_q acc_q @6..14 --marker @11 --wavedrom -
```

## Why acc_q took the wrong value

```hdl-scope
wave why acc_q @11
```

The assignment that loaded `acc_q` at @10 read `in_data = 0x7` and `acc_q = 0xb`; 0xb + 7
is 0x12, but 0x10 was stored. The logic that drives `acc_q`, as elaborated:

```hdl-scope caption="The logic in front of u_acc.acc_q: the ?: on the in_data == 7 path masks bit 1 with & ~8'd2"
sv schematic top.u_acc.acc_q --wavedrom -
```

## Fix

Drop the special case: `acc_q <= (state_q == IDLE ? '0 : acc_q) + in_data;`. A check
that would have caught it in the run itself:

```hdl-scope
wave check 'in_valid && in_ready && state_q != IDLE |=> acc_q == $past(acc_q) + $past(in_data)'
```
