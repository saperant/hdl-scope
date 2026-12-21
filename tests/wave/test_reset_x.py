"""Reset inference, @reset, and xcheck, on a small hand-written trace.

xreset.vcd: clk with rising edges at 5, 15, 25 ns ...; rst_n low until 20 ns; q is x until
35 ns; d is z throughout; g is 1x00 from 60 to 80 ns.
"""

import json
import os

from .conftest import FIXTURES

XVCD = os.path.join(FIXTURES, "xreset.vcd")


def test_reset_inferred(run, tmp_path):
    db = tmp_path / "x.db"
    run("build", "--trace", XVCD, "--out", db)
    out = run("status", "--db", db)[1]
    assert "reset: top.rst_n, active low, released @1 (@reset)" in out
    rows = run("show", "--db", db, "rst_n", "@reset-1..reset+1", "--no-fold")[1].splitlines()
    assert [r.split() for r in rows[1:]] == [["@0", "0"], ["@1", "1"], ["@2", "1"]]
    code, _, err = run("value", "--db", db, "@reset-5", "q")
    assert code == 1 and "before cycle 0" in err


def test_reset_named_and_missing(run, tmp_path):
    db = tmp_path / "x.db"
    code, _, err = run("build", "--trace", XVCD, "--out", db, "--reset", "d")
    assert code == 1 and "never released" in err
    code, _, err = run("build", "--trace", XVCD, "--out", db, "--reset", "q")
    assert code == 1 and "one bit" in err


def test_xcheck(run, tmp_path):
    db = tmp_path / "x.db"
    run("build", "--trace", XVCD, "--out", db)
    out = run("xcheck", "--db", db)[1].splitlines()
    assert out == [
        "top.d  x @1..19 (19 cycles in 1 run, to the end)",
        "top.q  x @1..2 (2 cycles in 1 run)",
        "top.g  x @5..6 (2 cycles in 1 run)",
        "3 of 5 signals have x or z in @reset..",
    ]
    out = run("xcheck", "--db", db, "q", "--in", "@0..")[1].splitlines()
    assert out[0] == "top.q  x @0..2 (3 cycles in 1 run)"
    assert run("xcheck", "--db", db, "--in", "@8..")[1].splitlines()[-1] == \
        "1 of 5 signals have x or z in @8.."
    rec = json.loads(run("xcheck", "--db", db, "g", "--json")[1])
    assert rec == [{"signal": "top.g", "first": 5, "runs": [[5, 6]], "total": 2,
                    "to_end": False}]
    out = run("xcheck", "--db", db, "--exclude", "d", "--exclude", "top.g")[1].splitlines()
    assert out[0] == "top.q  x @1..2 (2 cycles in 1 run)" and len(out) == 2


def test_xcheck_on_the_fixture_design(run, indexed):
    # the fixture design resets everything: nothing is x after reset
    assert "no x or z in @reset.." in run("xcheck", "--db", indexed[1])[1]
