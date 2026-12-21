import os

import pytest

from hdl_scope.wave import cli
from hdl_scope.wave.build import build
from hdl_scope.wave.trace import Trace

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
TRACES = ["icarus.vcd", "verilator.fst"]


@pytest.fixture(scope="session", params=TRACES)
def indexed(request, tmp_path_factory):
    """(trace file, index path) for each simulator's trace of the fixture design."""
    trace = os.path.join(FIXTURES, request.param)
    out = str(tmp_path_factory.mktemp(request.param.replace(".", "_")) / "trace.db")
    build(trace, out)
    return trace, out


@pytest.fixture
def tr(indexed):
    return Trace.open(indexed[1])


@pytest.fixture
def run(capsys):
    """Run the CLI; returns (exit code, stdout, stderr)."""
    def go(*args):
        code = cli.main([str(a) for a in args])
        out = capsys.readouterr()
        return code, out.out, out.err
    return go


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return str(p)
