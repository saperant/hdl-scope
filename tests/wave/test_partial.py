"""Indexing part of a trace: --scope and a window of time."""

import os

from .conftest import FIXTURES

FST = os.path.join(FIXTURES, "verilator.fst")


def test_scope(run, tmp_path):
    db = tmp_path / "s.db"
    out = run("build", "--trace", FST, "--out", db, "--scope", "u_acc")[1]
    assert "62 cycles of TOP.clk" in out  # the clock is kept
    names = run("signals", "--db", db, "--limit", "0")[1].split()
    assert "TOP.top.u_acc.acc_q[7:0]" in names and "TOP.top.cnt_q[7:0]" not in names
    assert "only u_acc (and clocks, resets)" in run("status", "--db", db)[1]
    assert "reset: TOP.rst" in run("status", "--db", db)[1]
    code, _, err = run("build", "--trace", FST, "--out", db, "--scope", "nope.nothing")
    assert code == 0 or "no signal there" in err


def test_window(run, tmp_path):
    full, part = tmp_path / "f.db", tmp_path / "w.db"
    run("build", "--trace", FST, "--out", full)
    run("build", "--trace", FST, "--out", part, "--from", "200ns", "--to", "400ns")
    assert "only 200ns..400ns" in run("status", "--db", part)[1]
    # the same values at the same times; the value at the window's start is kept
    for t in ("200ns", "253ns", "400ns"):
        a = run("value", "--db", full, f"@{t}", "u_acc.acc_q")[1].split(" (")[0]
        b = run("value", "--db", part, f"@{t}", "u_acc.acc_q")[1].split(" (")[0]
        assert a == b, t
    # nothing after the window
    code, _, err = run("changes", "--db", part, "tick_q", "@450ns..")
    assert code == 1 and "after the end of the trace (400ns)" in err
    # rebuild keeps the window
    assert "only 200ns..400ns" in (run("rebuild", "--db", part), run("status", "--db",
                                                                        part)[1])[1]
