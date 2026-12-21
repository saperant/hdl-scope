"""diff on Icarus runs of the fixture: icarus_mutant.vcd drops bit 1 of item 7 in the
accumulator (a design bug); icarus_late_reset.vcd releases reset a cycle later (stimulus)."""

import json
import os

from .conftest import FIXTURES

VCD = os.path.join(FIXTURES, "icarus.vcd")


def _db(run, tmp_path):
    db = tmp_path / "idx" / "trace.db"
    run("build", "--trace", VCD, "--out", db)
    return db


def test_a_design_difference(run, tmp_path):
    db = _db(run, tmp_path)
    out = run("diff", "--db", db, os.path.join(FIXTURES, "icarus_mutant.vcd"))[1].splitlines()
    assert out[0] == "first difference @11: 3 signals"  # tb.sum and tb.dut.sum are one net
    assert "  @11    tb.dut.u_acc.acc_q  0x12 (icarus.vcd) / 0x10 (icarus_mutant.vcd)" in out
    assert out[-1].startswith("no input differs at that cycle: the difference starts in the "
                              "design (look at tb.dut.u_acc.acc_q @11")
    # the other run's index is kept beside this one, and reused
    assert list((tmp_path / "idx" / "diff").glob("icarus_mutant_vcd-*.db"))


def test_a_stimulus_difference(run, tmp_path):
    db = _db(run, tmp_path)
    out = run("diff", "--db", db, os.path.join(FIXTURES, "icarus_late_reset.vcd"),
              "--first")[1].splitlines()
    assert out[0] == "first difference @1: 2 signals"
    assert out[2].endswith("tb.rst  0 (icarus.vcd) / 1 (icarus_late_reset.vcd)  (stimulus)")
    assert out[3] == ("an input of the design differs first: a stimulus difference, not a "
                      "design one (tb.rst)")
    assert out[4] == "the runs have 62 and 63 cycles; compared @0..61"


def test_no_difference_and_named_signals(run, tmp_path):
    db = _db(run, tmp_path)
    assert run("diff", "--db", db, VCD)[1].startswith("no difference in 62 cycles over")
    mut = os.path.join(FIXTURES, "icarus_mutant.vcd")
    recs = json.loads(run("diff", "--db", db, mut, "cnt_q", "--json")[1])
    assert recs == []
    recs = json.loads(run("diff", "--db", db, mut, "u_acc.acc_q", "--json")[1])
    assert recs[0]["cycle"] == 11 and recs[0]["icarus.vcd"] == 0x12
