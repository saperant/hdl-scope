---
title: Timer interrupt fires every 3 cycles instead of every 6
subtitle: CTRL.threshold is written from the wrong bits of wdata
author: hdl-scope agent triage
date: 2026-12-21
status: fixed
severity: medium
design: rtl/timer.sv (built with -DBUG)
trace: bad.vcd against good.vcd
---

## Summary

Firmware writes `CTRL = 0x0417` (enable, irq_en, threshold 5, mode Periodic). In the
failing build the timer interrupt comes every 3 cycles where the good build gives one every
6. The two runs part on the cycle after the write: the register `ctrl_q` holds 0x40b
instead of 0x417. Decoded with the register's own struct type from the design, only the
`threshold` field is wrong, 2 instead of 5: it was written from `wdata[8:3]`, one bit too
high.

## The register, field by field

```hdl-scope caption="ctrl_q @3, the cycle after the write, failing run against the good one; fields from the ctrl_t struct in the design"
wave bits ctrl_q @3 --vs good.vcd --wavedrom -
wave bits ctrl_q @3 --vs good.vcd
```

## The write and what followed

```hdl-scope caption="The bus write @2 and the interrupt: red where the failing run differs"
wave diff good.vcd wr_en wdata ctrl_q count_q irq --window @0..14 --wavedrom -
```

## Why

```hdl-scope
wave why ctrl_q @3
```

The register is written field by field; the `threshold` line takes `wdata[8:3]`, so the
bits of `threshold` are `wdata` shifted down by one, `0x417 >> 3 & 0x3f = 2`.

```hdl-scope caption="The logic that loads ctrl_q"
sv schematic ctrl_q --depth 1 --wavedrom -
```

## Fix

`ctrl_q.threshold <= wdata[7:2];`, which is what the struct says (`threshold` is bits
7..2 of `ctrl_t`). Writing the whole struct, `ctrl_q <= ctrl_t'(wdata);`, would have made
the slice impossible to get wrong.
