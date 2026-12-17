"""GHDL's traces of the VHDL twin of the fixture design: GHW with enums and records, VCD
with what GHDL leaves out, and conditions written in VHDL."""

import os

import pytest
from conftest import FIXTURES


@pytest.fixture(scope="module")
def ghw(tmp_path_factory):
    from wave_scope.build import build
    out = str(tmp_path_factory.mktemp("ghw") / "t.db")
    build(os.path.join(FIXTURES, "ghdl.ghw"), out)
    return out


def test_ghw_clock_reset_and_enums(run, ghw):
    st = run("status", "--db", ghw)[1]
    assert "62 rising edges of tb.clk" in st and "reset: tb.rst, active high" in st
    out = run("value", "--db", ghw, "@5", "state_q", "acc_q")[1].splitlines()
    assert out[0] == "tb.dut.u_acc.state_q = emit (0x2) @5 (since @5; before sum (0x1))"
    assert out[1].startswith("tb.dut.u_acc.acc_q = 0xa @5")


def test_enum_labels_without_case(run, ghw):
    # VHDL labels are case-insensitive; GHW stores them lower case
    a = run("when", "--db", ghw, "state_q == EMIT")[1]
    assert a.splitlines()[0] == "@5..6  (2 cycles)"
    assert a == run("when", "--db", ghw, "u_acc.STATE_Q == emit")[1]


def test_vhdl_conditions(run, ghw):
    v = run("when", "--db", ghw, "state_q = EMIT and out_ready = '1'")[1]
    sv = run("when", "--db", ghw, "state_q == EMIT && out_ready == 1")[1]
    assert v == sv and v.startswith("@6")
    assert run("when", "--db", ghw, 'tick_q(2 downto 0) = "111"')[1] == \
        run("when", "--db", ghw, "tick_q[2:0] == 3'b111")[1]
    assert run("when", "--db", ghw, 'acc_q = x"0A"')[1] == \
        run("when", "--db", ghw, "acc_q == 8'h0a")[1]
    assert run("when", "--db", ghw, "rising_edge(out_valid)")[1] == \
        run("when", "--db", ghw, "$rose(out_valid)")[1]


def test_record_interface(run, ghw):
    out = run("txn", "--db", ghw)[1]
    assert "tb.dut.req  valid valid, data data last" in out
    assert "tb.dut.sum  valid sum_valid, data sum" in out
    out = run("txn", "--db", ghw, "tb.dut.req", "--limit", "1")[1].splitlines()
    assert out[0].split() == ["#0", "@1", "data=0x1", "last=0"]


def test_ghdl_vcd_says_what_it_left_out(run, tmp_path):
    out = run("build", "--trace", os.path.join(FIXTURES, "ghdl.vcd"), "--out",
              tmp_path / "v.db")[1]
    assert "note: the VCD says" in out and "state_q" in out and ".ghw" in out
