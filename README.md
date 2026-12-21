# hdl-scope

Cscope-style indexed exploration of hardware designs and their simulation traces, made for
AI agents and for people in a terminal. Three tools, one package:

| tool | what it indexes | frontend | guide |
| --- | --- | --- | --- |
| `hdl-scope sv` (`slang-scope`) | elaborated SystemVerilog | [slang](https://github.com/MikePopoloski/slang) (pyslang) | [docs/sv.md](docs/sv.md) |
| `hdl-scope vhdl` (`vhdl-scope`) | elaborated VHDL | [GHDL](https://github.com/ghdl/ghdl) (pyGHDL + libghdl) | [docs/vhdl.md](docs/vhdl.md) |
| `hdl-scope wave` (`wave-scope`) | simulation traces (VCD, FST, GHW) | [wellen](https://github.com/ekiwi/wellen) (pywellen) | [docs/wave.md](docs/wave.md) |

The SystemVerilog and VHDL indexers build the same index with the same commands and output,
one per language. The trace tool answers questions about a run, and with either index it can
also say why a signal took a value.

They are one package, `hdl-scope`. The three tools it replaces were separate repositories
(`saperant/slang-scope`, `saperant/vhdl-scope`, `saperant/wave-scope`); their whole history
is here. Their commands are still installed with the same arguments and output, and their
Python imports still work: `slang_scope`, `vhdl_scope` and `wave_scope` are
`hdl_scope.sv`, `hdl_scope.vhdl` and `hdl_scope.wave` under the old names.

## Use

```
uv tool install 'git+https://github.com/saperant/hdl-scope'

hdl-scope build -f files.f --top soc_top        # the language from the files: .sv / .v or .vhd
hdl-scope drivers soc_top.u_core.result_q       # what assigns it, across the hierarchy
hdl-scope fanin soc_top.u_core.result_q --depth 3

hdl-scope build --trace sim/run.fst --index .slang-scope/index.db
hdl-scope when 'tb.y != tb.exp_y' --first 1     # the first bad cycle
hdl-scope why soc_top.u_core.result_q @1042     # the assignment, the branch taken, its inputs
hdl-scope why tb.dut.y @1042 --vs pass.fst      # with a passing run: where the two runs part

hdl-scope doctor                                # what this install can do, what is missing
```

A design command reads the nearest index of either language above the current directory
(or `--db FILE`); `hdl-scope sv|vhdl|wave ...` names one tool. `hdl-scope --help` lists the
rest.

At a terminal the answers are in color (the assignment taken, true and false conditions,
file:line); `NO_COLOR=1` or `HDL_SCOPE_COLOR=never` turns that off, and pipes and `--json`
never have it.

**For agents:** [skills/hdl-scope/SKILL.md](skills/hdl-scope/SKILL.md) is the guide to give
an agent (which command answers which question, and the loop for a failing simulation). It
ships with the package: `hdl-scope skill` prints it, and `hdl-scope skill --install` writes
it to `~/.claude/skills/hdl-scope/`. `hdl-scope mcp --cwd DIR` serves every command as MCP
tools on stdio:

```
claude mcp add hdl-scope -- hdl-scope mcp --cwd /path/to/design
```

SystemVerilog and traces need nothing more: pyslang and pywellen are wheels. VHDL also needs
pyGHDL and libghdl from the same GHDL 6.1.0 build, which are not on PyPI; the development
image in `.devcontainer` has them (see [docs/vhdl.md](docs/vhdl.md#install)).

## Reports

What the tools find can be drawn as [WaveDrom](https://wavedrom.com) diagrams: the cycles
around a failure (`wave export ... --wavedrom`), a failing run against a passing one
(`wave diff ... --wavedrom`), a register's fields in both runs (`wave bits ... --vs`), the
logic in front of a signal (`sv schematic`) and both sides of each clock domain crossing
(`sv cdc --wavedrom`). `hdl-scope report bug.md` turns a Markdown write-up whose
`hdl-scope` blocks run those commands into a PDF, so an agent can hand a root cause to a
person with the evidence drawn. See [docs/report.md](docs/report.md) and the examples, each
with its RTL, traces, Markdown and PDF:

| example | |
| --- | --- |
| [acc-regression](examples/acc-regression/report.pdf) | a regression found by comparing a failing run with a passing one |
| [cdc-review](examples/cdc-review/report.pdf) | a clock domain crossing review, crossings drawn by clock |
| [csr-fields](examples/csr-fields/report.pdf) | a register written from the wrong bits, field by field in two runs |

## Develop

```
uv sync --all-extras
uv run ruff check
uv run pytest -q          # tests/sv, tests/wave; tests/vhdl too where pyGHDL is installed
.devcontainer/build.sh && .devcontainer/build.sh run pytest -q   # everything, with GHDL
```

| path | |
| --- | --- |
| `src/hdl_scope/core` | what both design indexes share: the index file, name resolution, tracing, the Python API, the query commands, checks, diff, explanations |
| `src/hdl_scope/sv` | SystemVerilog: the slang frontend (`index.py`), its tables and words (`db.py`), its command line |
| `src/hdl_scope/vhdl` | VHDL: the GHDL frontend (`ghdl.py`, `index.py`), its tables and words (`db.py`), its command line |
| `src/hdl_scope/wave` | the trace index, and its join with either design index |
| `src/hdl_scope/cli.py` | the `hdl-scope` command: which tool a command line is for |
| `src/hdl_scope/mcp.py` | the MCP server (`hdl-scope mcp`, `slang-scope mcp`) |
| `src/hdl_scope/wavedrom.py`, `src/hdl_scope/report.py` | WaveDrom diagrams drawn as SVG; `hdl-scope report` |
| `tests/sv`, `tests/vhdl`, `tests/wave`, `tests/report` | the tests of each, with their fixtures |
| `examples/` | reports made with `hdl-scope report`, with the designs and traces behind them |

Both design indexes have the same tables (each language's `db.py`), so one copy of the code
reads either. What a language says differently in its messages (module or entity, `pkg::x`
or `pkg.x`, slang or GHDL) is its `db.KIND`. `sv.core`, `sv.query` and the other modules of
the old layout re-export the shared ones.

## Next

[bench/](bench/README.md) has generated designs with known bugs in both languages and a
scorer that follows `why` from each failure to the bug. Walking back from the failure
finds 17 of 18; `why --vs` against a passing run finds all 18, each in one call. Next: a
release on PyPI with a terminal UX for people.

## License

MIT, see [LICENSE](LICENSE).
