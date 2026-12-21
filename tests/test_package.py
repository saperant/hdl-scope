"""The one package: the hdl-scope command and the old import names."""

import contextlib
import io
import subprocess
import sys

from hdl_scope import cli


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = cli.run(list(argv))
    return code, out.getvalue()


def test_lists_the_tools():
    code, out = run("--help")
    assert code == 0
    for tool in ("sv", "vhdl", "wave"):
        assert f"  {tool} " in out


def test_unknown_tool():
    code, out = run("verilog")
    assert code == 2 and "unknown tool 'verilog'" in out


def test_runs_a_tool():
    import pytest

    for tool in ("sv", "vhdl", "wave"):
        with pytest.raises(SystemExit) as e:
            run(tool, "--help")
        assert e.value.code == 0


def test_old_imports_are_the_same_modules():
    # run in a fresh interpreter, so the old names are imported first
    code = """
import slang_scope, slang_scope.trace, vhdl_scope.core, wave_scope
import hdl_scope.sv, hdl_scope.sv.trace, hdl_scope.vhdl.core, hdl_scope.wave
from slang_scope.trace import Edge
assert slang_scope is hdl_scope.sv
assert slang_scope.trace is hdl_scope.sv.trace and Edge is hdl_scope.sv.trace.Edge
assert vhdl_scope.core is hdl_scope.vhdl.core
assert wave_scope.open is hdl_scope.wave.open
assert hdl_scope.sv.trace.__spec__.name == "hdl_scope.sv.trace"
from slang_scope import Design
assert Design is hdl_scope.sv.api.Design
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
