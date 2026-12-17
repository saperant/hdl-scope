"""why, why-not and unmatched: the trace joined with slang-scope's index of the fixture RTL."""

import json
import os

import pytest
from conftest import FIXTURES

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
    assert "       else of if (rst): true" in out
    assert "       case (state_q) IDLE, SUM: true" in out
    assert "       reads @11: acc_q = 0x12, in_data = 0x8" in out
    assert any(ln.startswith("  -- always_ff") and ln.endswith("acc_q <= '0;  [not taken]")
               for ln in out)
    rec = json.loads(run("why", "--db", joined, "u_acc.acc_q", "@12", "--json")[1])[0]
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
    assert out[i + 3].strip() == "if (out_ready): false"


def test_unmatched(run, joined):
    out = run("unmatched", "--db", joined)[1].splitlines()[0]
    assert out.endswith("21 signals matched, 0 only in the design, 0 only in the trace")


def test_no_design(run, indexed, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, _, err = run("why", "--db", indexed[1], "u_acc.acc_q", "@12", "--design",
                       tmp_path / "none.db")
    assert code == 1 and "no slang-scope index" in err
