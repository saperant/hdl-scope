"""Several clocks, falling edges, and inferring gated and late clocks (twoclk.vcd).

clk: period 10 ns, rising at 5, 15, ...; gclk: clk gated off from 300 to 400 ns;
slow_clk: period 40 ns, rising from 200 ns on; q counts on slow_clk's rising edges, n on
clk's falling edges.
"""

import os

import pytest

from hdl_scope.wave.build import build
from hdl_scope.wave.trace import QueryError, Trace

from .conftest import FIXTURES

TWO = os.path.join(FIXTURES, "twoclk.vcd")


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    out = str(tmp_path_factory.mktemp("two") / "t.db")
    build(TWO, out)
    return out


def test_every_clock_found(run, db):
    out = run("status", "--db", db)[1]
    assert "60 rising edges of top.clk, period 10ns" in out
    # gclk is gated for 110 ns; slow_clk starts after 200 ns of nothing
    assert "other clocks: top.gclk (50 cycles), top.slow_clk (10 cycles)" in out


def test_domain(run, db):
    rows = run("show", "--db", db, "--domain", "slow_clk", "q", "@0..2")[1].splitlines()
    assert [r.split() for r in rows[1:]] == [["@0", "0x1"], ["@1", "0x2"], ["@2", "0x3"]]
    tr = Trace.open(db, "slow_clk")
    assert tr.clock == "top.slow_clk" and len(tr.edges) == 10


def test_a_cycle_of_another_clock(run, db):
    assert run("value", "--db", db, "@slow_clk:3", "q")[1].strip() == \
        "top.q = 0x4 @slow_clk:3 (since @31; before 0x3)"
    code, _, err = run("value", "--db", db, "@slow_clk:10", "q")
    assert code == 1 and "slow_clk has cycles 0..9" in err
    code, _, err = run("value", "--db", db, "@nope:1", "q")
    assert code == 1 and "not a clock of the index" in err


def test_falling_edges(run, db, tmp_path):
    # n changes on clk's falling edges: the falling-edge domain samples each value once
    rows = run("show", "--db", db, "--domain", "clk:neg", "n", "@0..2")[1].splitlines()
    assert [r.split() for r in rows[1:]] == [["@0", "0x1"], ["@1", "0x2"], ["@2", "0x3"]]
    neg = tmp_path / "neg.db"
    out = run("build", "--trace", TWO, "--out", neg, "--edge", "neg")[1]
    assert "59 cycles of top.clk" in out
    assert "59 falling edges of top.clk" in run("status", "--db", neg)[1]
    assert run("rebuild", "--db", neg)[1].count("59 cycles") == 1  # rebuild keeps --edge


def test_clock_spec_errors(db):
    with pytest.raises(QueryError):
        Trace.open(db, "clk:sideways")
