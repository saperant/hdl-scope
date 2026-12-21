# Reports: WaveDrom diagrams and PDFs

hdl-scope draws what it finds as [WaveDrom](https://wavedrom.com) diagrams, and
`hdl-scope report` turns a Markdown write-up of a bug into a PDF (or one HTML page) whose
diagrams and listings are made from the indexes when the report is made. An agent that has
root-caused a failure writes the Markdown; the reader gets the waveform, the register map
and the logic in front of them, not a description of them.

Examples, each with its RTL, its traces, the Markdown and the PDF it makes:

| example | shows |
| --- | --- |
| [examples/acc-regression](../examples/acc-regression/report.pdf) | a failing run against a passing one: where they part, the bit that differs, `why`, the logic that drops the bit |
| [examples/cdc-review](../examples/cdc-review/report.pdf) | a CDC review: the crossings, both sides of each drawn by clock domain, a correct synchronizer for comparison, the run around a multi-bit crossing, a hand-drawn diagram of the hazard |
| [examples/csr-fields](../examples/csr-fields/report.pdf) | a register written from the wrong bits: the register map of two runs field by field (fields from the design's packed struct), the write and its effect |

## The diagrams

| command | diagram |
| --- | --- |
| `hdl-scope wave export SIG... @A..B --wavedrom F` | timing: the clock, a lane per signal, a column per cycle (`--marker @T` draws a line, `--title`) |
| `hdl-scope wave diff OTHER [SIG...] --wavedrom F` | timing of two runs, each signal lane under lane, red where the second run differs, a line at the first difference (`--window @A..B`) |
| `hdl-scope wave bits SIG @T [--vs OTHER] --wavedrom F` | a register map: the fields (a packed struct's members from the design index, or `--fields`), the value of each in one run or two, the differing fields red |
| `hdl-scope sv schematic SIG --wavedrom F` | logic: the gates and flip-flops in front of a signal, as the source writes them (`--depth N`) |
| `hdl-scope sv cdc --wavedrom F` | logic: the registers on both sides of each clock domain crossing, coloured by clock |

`F` is `name.json` (WaveJSON), `name.svg` (the picture) or `-` (the WaveJSON on stdout).
The WaveJSON is WaveDrom's own: the WaveDrom editor, `wavedrom-cli` and the WaveDrom plugins
of Sphinx, AsciiDoctor and MkDocs draw it too. hdl-scope draws it itself, in Python, with
nothing else installed. It draws the part of WaveDrom that these diagrams and hand-written
ones use: all wave characters, data, groups, `period`, `node` / `edge` arrows, `head` /
`foot` with `tick`; bit fields with `bits name attr type` and `lanes`; gate trees, where a
gate named `DFF clk` is a flip-flop on that clock.

## Writing a report

A report is Markdown with a front matter for its title block and two kinds of fenced block:

````markdown
---
title: Sum is short by 2 after item 7
subtitle: regression in u_acc
author: CI triage
date: 2026-12-21
status: open
severity: high
design: rtl/top.sv
trace: bad.vcd against good.vcd
---

## Where the runs part

```hdl-scope caption="The accumulator in both runs"
wave diff good.vcd acc_q sum --wavedrom -
```

```hdl-scope
wave why acc_q @11
```

```wavedrom caption="Drawn by hand"
{ signal: [ { name: "clk", wave: "p..." }, { name: "req", wave: "01.0" } ] }
```
````

- A `hdl-scope` block holds commands, one per line (the `hdl-scope` in front is optional).
  They run when the report is made, in the Markdown file's folder (or `--cwd DIR`), so they
  find the indexes there. A command that prints a diagram (`--wavedrom -`) becomes a figure,
  captioned with the command unless `caption="..."` says otherwise; any other command's
  output is shown under the command line. `hide` leaves out the command line; `source`
  adds the WaveJSON under a figure.
- A `wavedrom` block is WaveJSON, written as JSON or as WaveDrom's relaxed JSON (bare keys,
  single quotes, trailing commas).
- A command that fails is shown in red and reported; `--strict` makes the report fail.
- The front matter keys `title subtitle author date status severity design trace commit
  test` make the title block; `status` and `severity` are badges (open / high red,
  medium orange, fixed / low green).

```
hdl-scope report bug.md                 # bug.pdf beside it
hdl-scope report bug.md -o bug.html     # one self-contained page
hdl-scope report bug.md --strict        # exit 1 if a block failed (CI)
```

A PDF is made with WeasyPrint when it is installed (`pip install 'hdl-scope[pdf]'`; it needs
Pango from the system), or else with a Chrome, Chromium or Edge on the machine (headless;
`--browser PATH` names one, `--engine chrome` prefers it). `.html` needs neither.

## Limits

- `schematic` draws an assignment's right-hand side as gates when the source parses as
  SystemVerilog with the build's macros. Several assignments of one signal become a MUX of
  their values with the signals that select between them; fields or bits written side by
  side become a `{}`. VHDL processes are a box with their inputs for now.
- A register's enable is the `if` conditions around its assignment; the branch of an
  asynchronous (or reset-named) reset is left out, as is a synchronous clear to a constant.
- A timing diagram shows values per cycle of the indexed clock (or `--domain`), so a pulse
  between two edges does not show: `wave glitches` finds those.
