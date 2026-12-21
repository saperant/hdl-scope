"""glitches on glitch.vcd: clk rising at 5, 15, ... ns; p pulses 0->1->0 at 41..43 ns,
inside cycle 3 and unseen by the clock; m goes to 1 at 61 ns and to 2 at 63 ns, inside
cycle 5; s changes once a cycle."""

import json
import os

from .conftest import FIXTURES


def test_glitches(run, tmp_path):
    db = tmp_path / "g.db"
    run("build", "--trace", os.path.join(FIXTURES, "glitch.vcd"), "--out", db)
    out = run("glitches", "--db", db)[1].splitlines()
    assert out == [
        "top.p  1 cycle with more than one change: @3; pulses the clock does not see at @3",
        "top.m  1 cycle with more than one change: @5",
    ]
    assert run("glitches", "--db", db, "--in", "@4..")[1].splitlines() == out[1:]
    rec = json.loads(run("glitches", "--db", db, "top.p", "--json")[1])
    assert rec == [{"signal": "top.p", "cycles": {"3": 2}, "hidden": [3]}]
    # the pulse is invisible to cycle values: p reads 0 in every cycle
    assert "never" in run("when", "--db", db, "p")[1]


def test_no_glitches_in_the_fixture_design(run, indexed):
    assert "no signal changes more than once" in run("glitches", "--db", indexed[1])[1]
