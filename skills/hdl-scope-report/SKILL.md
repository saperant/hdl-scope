---
name: hdl-scope-report
description: Write up an RTL bug you have root-caused as a PDF report with waveforms, register maps and logic diagrams made from the design and trace indexes. Use after debugging with slang-scope, vhdl-scope or wave-scope, when the findings go to a person (a bug ticket, a review, a CI artifact).
---

# hdl-scope report

You found the cause of a failure. A person now has to believe it and fix it: show them the
cycles, the bits and the logic instead of describing them. `hdl-scope report` makes a PDF
from Markdown in which every diagram and listing is produced by hdl-scope commands when
the report is made, so nothing in it is copied by hand or out of date.

## The diagrams

Each of these prints WaveDrom JSON with `--wavedrom -` (a report embeds it), or writes
`FILE.svg` / `FILE.json`:

| to show | command |
| --- | --- |
| the cycles around the failure | `wave export SIG... @A..B --marker @T --wavedrom -` |
| a failing run against a passing one | `wave diff pass.vcd [SIG...] --wavedrom -` (red where they differ, a line at the first difference) |
| which bits / fields of a register are wrong | `wave bits SIG @T --vs pass.vcd --wavedrom -` (fields from a packed struct in the design, or `--fields name:hi:lo,...`) |
| the logic that computes a wrong value | `sv schematic SIG --depth 2 --wavedrom -` |
| clock domain crossings | `sv cdc --unsynced --wavedrom -` (both sides of each crossing, coloured by clock) |

Keep a timing diagram to the cycles that matter: 8 to 20 columns read well, the limit is
96. Name the signals the reader needs, in the order of cause to effect.

## Write the report

Put `report.md` where the indexes are (the folder with `.slang-scope` and `.wave-scope`):

````markdown
---
title: <the symptom, in one line>
subtitle: <the cause, in one line>
author: <you>
date: <today>
status: open
severity: high
design: <top files>
trace: <failing trace> against <passing trace>
---

## Summary

<3 to 5 sentences: what failed, where it starts (signal and cycle), the root cause with
file:line, and whether the stimulus or the design differs.>

## Where the runs part

```hdl-scope caption="..."
wave diff pass.vcd SIG1 SIG2 --wavedrom -
```

## Why

```hdl-scope
wave why SIG @N
```

```hdl-scope caption="The logic in front of SIG"
sv schematic top.u_x.SIG --wavedrom -
```

## Fix

<the change, as code>
````

- In a `hdl-scope` block, one command per line; a command with `--wavedrom -` becomes a
  figure (caption it with `caption="..."`), any other command's text output is shown with
  the command line. `hide` drops the command line.
- A `wavedrom` block is WaveJSON you write yourself: use it for what a simulation cannot
  show (a metastable capture, the timing a protocol requires).
- Every claim in the prose should have its block right after it.

Then:

```
hdl-scope report report.md --strict        # report.pdf; exit 1 if any block failed
hdl-scope report report.md -o report.html  # when no PDF engine is installed
```

`--strict` fails when a command in the report fails: fix the command, do not delete it. A
PDF needs WeasyPrint (`pip install 'hdl-scope[pdf]'`) or a Chrome / Chromium on the machine;
the HTML needs nothing. See `examples/*/report.md` in the hdl-scope repository for
complete reports.
