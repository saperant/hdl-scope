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


def test_build_finds_the_language(tmp_path):
    from hdl_scope.cli import Ambiguous, build_language

    (tmp_path / "files.f").write_text("// rtl\nrtl/a.vhd\nrtl/b.vhd  # two\n")
    (tmp_path / "sv.f").write_text("+incdir+rtl\nrtl/top.sv\n")
    assert build_language(["--top", "t", "a.sv", "b.v"]) == "sv"
    assert build_language(["--top", "t", "rtl/X.VHD"]) == "vhdl"
    assert build_language(["--top", "t", "-f", str(tmp_path / "files.f")]) == "vhdl"
    assert build_language(["-f", str(tmp_path / "sv.f"), "--top", "t"]) == "sv"
    assert build_language(["--top", "t", "--work=lib", "-f", "missing.f"]) == "vhdl"
    assert build_language(["--trace", "run.fst"]) == "wave"
    import pytest

    with pytest.raises(Ambiguous):
        build_language(["a.sv", "b.vhd"])


def test_commands_go_to_the_index_found(tmp_path, monkeypatch):
    from hdl_scope.cli import Ambiguous, route

    for var in ("SLANG_SCOPE_DB", "VHDL_SCOPE_DB"):
        monkeypatch.delenv(var, raising=False)
    deep = tmp_path / "a" / "b"
    deep.mkdir(parents=True)
    monkeypatch.chdir(deep)
    assert route(["drivers", "x"]) == ("sv", ["drivers", "x"])  # none: sv says how to build
    (tmp_path / ".vhdl-scope").mkdir()
    (tmp_path / ".vhdl-scope" / "index.db").write_bytes(b"")
    assert route(["drivers", "x"])[0] == "vhdl"
    (tmp_path / "a" / ".slang-scope").mkdir()
    (tmp_path / "a" / ".slang-scope" / "index.db").write_bytes(b"")
    assert route(["drivers", "x"])[0] == "sv"  # the nearest
    (tmp_path / "a" / ".vhdl-scope").mkdir()
    (tmp_path / "a" / ".vhdl-scope" / "index.db").write_bytes(b"")
    import pytest

    with pytest.raises(Ambiguous):
        route(["drivers", "x"])
    assert route(["vhdl", "drivers", "x"]) == ("vhdl", ["drivers", "x"])
    assert route(["when", "a == 1"]) == ("wave", ["when", "a == 1"])
    assert route(["wave", "status"]) == ("wave", ["status"])
