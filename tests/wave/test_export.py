import csv
import os

from .conftest import FIXTURES

FST = os.path.join(FIXTURES, "verilator.fst")


def test_csv_vcd_gtkw(run, tmp_path):
    db = tmp_path / "t.db"
    run("build", "--trace", FST, "--out", db)
    c, v, g = tmp_path / "e.csv", tmp_path / "e.vcd", tmp_path / "e.gtkw"
    code, out, _ = run("export", "--db", db, "cnt_q", "state_q", "@3..6", "--csv", c,
                       "--vcd", v, "--gtkw", g, "--marker", "@5")
    assert code == 0 and "4 cycles of 2 signals" in out
    rows = list(csv.reader(open(c)))
    assert rows[0] == ["cycle", "time_ps", "cnt_q", "state_q"]
    assert rows[3] == ["5", "55000", "5", "EMIT"]
    # the smaller VCD reads back with the same cycle values
    small = tmp_path / "s.db"
    assert "4 cycles of TOP.clk" in run("build", "--trace", v, "--out", small)[1]
    got = run("show", "--db", small, "cnt_q", "state_q", "--no-fold")[1].splitlines()[1:]
    want = run("show", "--db", db, "cnt_q", "state_q", "@3..6", "--no-fold",
               "--radix", "hex")[1].splitlines()[1:]
    assert [g.split()[1] for g in got] == [w.split()[1] for w in want]
    text = open(g).read()
    assert f'[dumpfile] "{FST}"' in text and "*-20.000000 55000 " in text
    assert "@22\nTOP.top.u_acc.state_q[1:0]\n" in text and "@28\nTOP.clk\n" in text


def test_export_needs_a_file(run, indexed):
    code, _, err = run("export", "--db", indexed[1], "cnt_q")
    assert code == 1 and "--csv FILE" in err
