# hdl-scope

Cscope-style indexed exploration of hardware designs and their simulation traces, made for
AI agents and for people in a terminal. Three tools, one workspace:

| package | what it indexes | frontend |
| --- | --- | --- |
| [slang-scope](packages/slang-scope) | elaborated SystemVerilog | [slang](https://github.com/MikePopoloski/slang) (pyslang) |
| [vhdl-scope](packages/vhdl-scope) | elaborated VHDL | [GHDL](https://github.com/ghdl/ghdl) (pyGHDL + libghdl) |
| [wave-scope](packages/wave-scope) | simulation traces (VCD, FST, GHW) | [wellen](https://github.com/ekiwi/wellen) (pywellen) |

slang-scope and vhdl-scope build the same index with the same commands and output, one per
language. wave-scope answers questions about a trace, and with either index it can also say
why a signal took a value.

Each package keeps its own name, version, command and `pyproject.toml`, so installing one
works as before. These used to be three repositories
(`saperant/slang-scope`, `saperant/vhdl-scope`, `saperant/wave-scope`); their whole history
is here under `packages/`.

## Working in the workspace

```
uv sync --all-packages --all-extras     # one venv with all three, from the one uv.lock
cd packages/slang-scope && uv run pytest -q
cd packages/wave-scope && uv run pytest -q
```

wave-scope uses the slang-scope and vhdl-scope next to it, so a change to either index is
tested against wave-scope in the same pull request.

vhdl-scope needs pyGHDL and libghdl from the same GHDL build, which are not on PyPI: its
tests run in the image from `packages/vhdl-scope/.devcontainer` (see its README).

Install a tool from here with, for example,

```
uv tool install 'git+https://github.com/saperant/hdl-scope#subdirectory=packages/slang-scope'
```

## Next

The two indexers share most of their schema, queries and checks (vhdl-scope began as a copy
of slang-scope). Moving that into a shared `scope-core` package is the next step.

## License

MIT, see [LICENSE](LICENSE).
