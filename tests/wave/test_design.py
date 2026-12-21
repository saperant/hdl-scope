"""why, why-not and unmatched: the trace joined with slang-scope's index of the fixture RTL."""

import json
import os

import pytest

from .conftest import FIXTURES

slang_scope = pytest.importorskip("slang_scope")
RTL = os.path.join(FIXTURES, "rtl")


@pytest.fixture(scope="module")
def design(tmp_path_factory):
    out = str(tmp_path_factory.mktemp("design") / "index.db")
    slang_scope.Design.build([os.path.join(RTL, "top.sv"), os.path.join(RTL, "acc.sv"),
                              "--top", "top"], out)
    return out


@pytest.fixture
def joined(run, indexed, design, tmp_path):
    db = tmp_path / "t.db"
    run("build", "--trace", indexed[0], "--out", db, "--index", design)
    return db


def test_why_a_register(run, joined):
    out = run("why", "--db", joined, "u_acc.acc_q", "@12")[1].splitlines()
    assert out[0] == "top.u_acc.acc_q = 0x1a @12 (since @12; before 0x12)"
    assert out[1].startswith("  <- always_ff posedge clk @11, ")
    assert out[1].endswith("acc.sv:32: acc_q <= (state_q == IDLE ? '0 : acc_q) + in_data;  "
                           "[taken]")
    assert "       else of if (rst): true  (rst = 0)" in out
    assert "       case (state_q) IDLE, SUM: true  (state_q = SUM (0x1))" in out
    assert "       reads @11: acc_q = 0x12, in_data = 0x8" in out
    assert out[-1] == "  (1 assignment not taken; --all lists them)"
    out = run("why", "--db", joined, "u_acc.acc_q", "@12", "--all")[1].splitlines()
    assert any(ln.startswith("  -- always_ff") and ln.endswith("acc_q <= '0;  [not taken]")
               for ln in out)
    rec = json.loads(run("why", "--db", joined, "u_acc.acc_q", "@12", "--json", "--all")[1])[0]
    assert [d["taken"] for d in rec["drivers"]] == [True, False]


def test_why_through_ports_and_deeper(run, joined):
    out = run("why", "--db", joined, "u_acc.out_data", "@12", "--depth", "2")[1]
    assert "assign out_data = acc_q;  [taken]" in out
    assert "top.u_acc.acc_q = 0x1a @12" in out  # one step further back
    assert "reads @11: acc_q = 0x12, in_data = 0x8" in out


def test_why_not(run, joined):
    # At @6 the accumulator is in EMIT; it would go to IDLE if out_ready had been 1 at @5.
    out = run("why-not", "--db", joined, "state_q", "==", "IDLE", "@6")[1].splitlines()
    assert out[0].startswith("why not top.u_acc.state_q == IDLE @6: it is ")
    i = next(k for k, ln in enumerate(out) if "EMIT: if (out_ready) state_q <= IDLE;" in ln)
    assert out[i].endswith("[not taken]  (assigns IDLE)")
    assert out[i + 3].strip() == "if (out_ready): false  (out_ready = 0)"
    # the assignments that give IDLE come first
    assert out[1].endswith("(assigns IDLE)")


def test_why_the_reset_at_cycle_0(run, joined):
    out = run("why", "--db", joined, "u_acc.state_q", "@0")[1].splitlines()
    assert out[1].startswith("  <- always_ff posedge clk before @0, ")
    assert out[1].endswith("state_q <= IDLE;  [taken]")
    assert out[2].strip() == "if (rst): true  (rst = 1)"


def test_unmatched(run, joined):
    out = run("unmatched", "--db", joined)[1].splitlines()[0]
    assert out.endswith("21 signals matched, 0 only in the design, 0 only in the trace")


def test_no_design(run, indexed, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, _, err = run("why", "--db", indexed[1], "u_acc.acc_q", "@12", "--design",
                       tmp_path / "none.db")
    assert code == 1 and "no slang-scope or vhdl-scope index" in err


def test_build_index_gives_a_vcd_enums_and_directions(run, design, tmp_path):
    db = tmp_path / "v.db"
    run("build", "--trace", os.path.join(FIXTURES, "icarus.vcd"), "--out", db,
        "--index", design)
    assert run("value", "--db", db, "@5", "state_q")[1].startswith(
        "tb.dut.u_acc.state_q = EMIT (0x2) @5")
    assert run("when", "--db", db, "state_q == EMIT")[1].splitlines()[0].startswith("@5..6")
    ports = run("ports", "--db", db, "u_acc")[1]
    assert "input   in_data[7:0]" in ports and "output  out_data[7:0]" in ports


def test_signed_signals_compare_and_print_signed(run, design, tmp_path):
    import sqlite3
    db = tmp_path / "s.db"
    run("build", "--trace", os.path.join(FIXTURES, "icarus.vcd"), "--out", db)
    con = sqlite3.connect(db)
    con.execute("UPDATE var SET signed=1 WHERE path LIKE '%u_acc.acc_q'")
    con.commit()
    con.close()
    # acc_q reaches 0x80 and above: negative once signed
    neg = run("when", "--db", db, "u_acc.acc_q < 0")[1]
    pos = run("when", "--db", db, "$unsigned(u_acc.acc_q) >= 128")[1]
    assert neg and neg == pos
    first = neg.split()[0].split("..")[0]
    out = run("value", "--db", db, "--radix", "dec", first, "u_acc.acc_q")[1]
    assert " = -" in out
