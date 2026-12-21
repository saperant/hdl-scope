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

## Install

```
uv tool install 'git+https://github.com/saperant/hdl-scope'
hdl-scope sv build --top top rtl/*.sv
hdl-scope sv tree
```

SystemVerilog and traces need nothing more: pyslang and pywellen are wheels. VHDL also needs
pyGHDL and libghdl from the same GHDL 6.1.0 build, which are not on PyPI; the development
image in `.devcontainer` has them (see [docs/vhdl.md](docs/vhdl.md#install)).

The usage guides written for agents are in [skills/](skills).

## Develop

```
uv sync --all-extras
uv run ruff check
uv run pytest -q          # tests/sv, tests/wave; tests/vhdl too where pyGHDL is installed
.devcontainer/build.sh && .devcontainer/build.sh run pytest -q   # everything, with GHDL
```

| path | |
| --- | --- |
| `src/hdl_scope/sv` | SystemVerilog: the slang frontend and its query side |
| `src/hdl_scope/vhdl` | VHDL: the GHDL frontend and its query side |
| `src/hdl_scope/wave` | the trace index, and its join with either design index |
| `src/hdl_scope/cli.py` | the `hdl-scope` command |
| `tests/sv`, `tests/vhdl`, `tests/wave` | the tests of each, with their fixtures |

## Next

The two indexers share most of their schema, queries and checks (the VHDL one began as a
copy of the SystemVerilog one). Moving that into one shared core under `src/hdl_scope`, so
that each language keeps only its frontend, is the next step.

## License

MIT, see [LICENSE](LICENSE).
