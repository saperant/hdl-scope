import json
import os

from .conftest import FIXTURES

FST = os.path.join(FIXTURES, "verilator.fst")


def test_cover_an_fsm(run, tmp_path):
    db = tmp_path / "t.db"
    run("build", "--trace", FST, "--out", db)
    out = run("cover", "--db", db, "state_q")[1].splitlines()
    assert out[0] == ("TOP.top.u_acc.state_q: 3 values over 60 cycles in @reset.., "
                      "29 transitions")
    assert out[1].split() == ["SUM", "35", "cycles", "first", "@2"]
    assert ["SUM", "->", "EMIT", "10"] in [ln.split() for ln in out]
    assert out[-1].strip() == "never taken, between values seen: IDLE->EMIT SUM->IDLE EMIT->SUM"
    rec = json.loads(run("cover", "--db", db, "state_q", "--json")[1])[0]
    assert rec["never"] == [] and {v["label"] for v in rec["values"]} == {"IDLE", "SUM", "EMIT"}
    # a range, and the counts add up
    rec = json.loads(run("cover", "--db", db, "state_q", "@0..9", "--json")[1])[0]
    assert rec["cycles"] == 10 and sum(v["cycles"] for v in rec["values"]) == 10


def test_toggles(run, indexed):
    out = run("toggles", "--db", indexed[1])[1].splitlines()
    assert any(ln.endswith("cnt_q  never rose: [7:6]; never fell: [7:5]") for ln in out)
    assert any(ln.endswith("rst  never rose") for ln in out)  # from @reset on
    # over the whole run rst rose... never: it starts high; but it fell
    whole = run("toggles", "--db", indexed[1], "rst", "--in", "@0..")[1].splitlines()
    assert whole[0].endswith("rst  never rose")


def test_toggles_never_changed(run, tmp_path):
    db = tmp_path / "x.db"
    run("build", "--trace", os.path.join(FIXTURES, "xreset.vcd"), "--out", db)
    out = run("toggles", "--db", db)[1].splitlines()
    assert out[0] == "top.d  never changed"
    # q goes from x to 1: a change, but no bit toggled between 0 and 1
    assert "top.q  never rose: [3:0]; never fell: [3:0] (it changed only to or from x or z)" in out
    assert out[-1].endswith("; 1 never changed")


def test_rebuild_reads_an_index_of_another_version(run, tmp_path):
    import sqlite3
    db = tmp_path / "t.db"
    run("build", "--trace", FST, "--out", db)
    con = sqlite3.connect(db)
    con.execute("UPDATE meta SET value='0' WHERE key='schema'")
    con.commit()
    con.close()
    assert run("status", "--db", db)[0] == 1
    code, out, _ = run("rebuild", "--db", db)
    assert code == 0 and "62 cycles" in out
