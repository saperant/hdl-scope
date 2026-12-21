"""GHDL's traces of the VHDL twin of the fixture design: GHW with enums and records, VCD
with what GHDL leaves out, and conditions written in VHDL."""

import os

import pytest

from .conftest import FIXTURES


@pytest.fixture(scope="module")
def ghw(tmp_path_factory):
    from hdl_scope.wave.build import build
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


INDEX = os.path.join(FIXTURES, "vhdl", "index.db")


@pytest.fixture(scope="module")
def joined(tmp_path_factory):
    pytest.importorskip("vhdl_scope")
    from hdl_scope.wave.build import build
    out = str(tmp_path_factory.mktemp("vj") / "t.db")
    build(os.path.join(FIXTURES, "ghdl.ghw"), out, design=INDEX)
    return out


def test_why_in_vhdl(run, joined, monkeypatch):
    monkeypatch.chdir(os.path.dirname(INDEX))  # the index's files are relative to it
    out = run("why", "--db", joined, "u_acc.acc_q", "@12")[1].splitlines()
    assert out[0] == "top.u_acc.acc_q = 0x1a @12 (since @12; before 0x12)"
    assert out[1].startswith("  <- process edge clk @11, ")
    assert out[1].endswith("acc.vhd:43: acc_q <= acc_q + unsigned(in_data);  [taken]")
    assert "       else of if (rst = '1'): true  (rst = 0)" in out
    assert "       case (state_q) IDLE, SUM: true  (state_q = sum (0x1))" in out
    assert "       else of if (state_q = IDLE): true  (state_q = sum (0x1))" in out
    assert "       reads @11: acc_q = 0x12, in_data = 0x8" in out


def test_why_not_in_vhdl(run, joined, monkeypatch):
    monkeypatch.chdir(os.path.dirname(INDEX))  # the index's files are relative to it
    out = run("why-not", "--db", joined, "state_q", "==", "IDLE", "@6")[1].splitlines()
    i = next(k for k, ln in enumerate(out) if "acc.vhd:53: state_q <= IDLE;" in ln)
    assert out[i].endswith("[not taken]  (assigns IDLE)")
    assert out[i + 2].strip() == "case (state_q) EMIT: true  (state_q = emit (0x2))"
    assert out[i + 3].strip() == "if (out_ready = '1'): false  (out_ready = 0)"


def test_why_the_vhdl_reset(run, joined, monkeypatch):
    monkeypatch.chdir(os.path.dirname(INDEX))  # the index's files are relative to it
    out = run("why", "--db", joined, "u_acc.state_q", "@0")[1].splitlines()
    assert out[1].endswith("acc.vhd:34: state_q <= IDLE;  [taken]")
    assert out[2].strip() == "if (rst = '1'): true  (rst = 1)"
