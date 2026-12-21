import json
import os

from .conftest import FIXTURES, write

FST = os.path.join(FIXTURES, "verilator.fst")


def test_build_status_and_staleness(run, tmp_path):
    db = tmp_path / "t.db"
    code, out, _ = run("build", "--trace", FST, "--out", db)
    assert code == 0 and "62 cycles of TOP.clk" in out
    code, out, _ = run("status", "--db", db)
    assert "62 rising edges of TOP.clk, period 10ns" in out and "STALE" not in out


def test_value(run, indexed):
    _, db = indexed
    code, out, _ = run("value", "--db", db, "@12", "u_acc.acc_q", "cnt_q")
    assert code == 0
    lines = out.splitlines()
    # Both are loaded at rising edge 12, so cycle 12 is the first to show the new value.
    assert lines[0].endswith("u_acc.acc_q = 0x1a @12 (since @12; before 0x12)")
    assert lines[1].endswith("cnt_q = 0x9 @12 (since @12; before 0x8)")
    # SIG @T reads the same as @T SIG
    assert run("value", "--db", db, "cnt_q", "@12")[1] == out.splitlines(True)[1]


def test_value_at_a_time(run, indexed):
    _, db = indexed
    # cnt_q becomes 9 at rising edge 12, at 125 ns (edge 0 at 5 ns, a period of 10 ns).
    assert "= 0x8 @124ns" in run("value", "--db", db, "@124ns", "cnt_q")[1]
    assert "= 0x9 @125ns" in run("value", "--db", db, "@125ns", "cnt_q")[1]


def test_changes_fold_counts(run, indexed):
    _, db = indexed
    out = run("changes", "--db", db, "tick_q", "@17..48")[1]
    assert "@17..32  0x0 .. 0xf (+1 every 1 cycle, 16 changes)" in out
    assert "@33..48  0x0 .. 0xf (+1 every 1 cycle, 16 changes)" in out
    out = run("changes", "--db", db, "tick_q", "@17..20", "--no-fold")[1]
    assert len(out.splitlines()) == 4


def test_when(run, indexed):
    _, db = indexed
    out = run("when", "--db", db, "u_acc.out_valid && !out_ready")[1]
    assert out.splitlines() == ["@5", "@29", "@53", "3 runs, 3 cycles in all"]
    out = run("when", "--db", db, "u_acc.out_valid", "--first", "2")[1]
    assert out.splitlines() == ["@5..6  (2 cycles)", "@12"]
    out = run("when", "--db", db, "--in", "@20..40", "tick_q[2:0]", "==", "7")[1]
    assert out.splitlines()[:3] == ["@24", "@32", "@40"]


def test_ambiguous_and_unknown_names(run, indexed):
    _, db = indexed
    code, _, err = run("value", "--db", db, "@3", "clk_nope")
    assert code == 1 and "no such signal" in err
    code, _, err = run("value", "--db", db, "@3", "in_*")
    assert code == 1 and "ambiguous" in err


def test_bad_places(run, indexed):
    _, db = indexed
    assert "cycles 0..61" in run("value", "--db", db, "@99", "cnt_q")[2]
    assert "unknown unit" in run("value", "--db", db, "@3parsecs", "cnt_q")[2]
    assert "whole number" in run("value", "--db", db, "@1.5ps", "cnt_q")[2]


def test_json(run, indexed):
    _, db = indexed
    recs = json.loads(run("value", "--db", db, "--json", "@12", "cnt_q")[1])
    assert recs[0]["value"] == 9 and recs[0]["at"] == "@12"


VCD = """$timescale 1ns $end
$scope module top $end
$var wire 1 ! a $end
$var wire 4 " v [3:0] $end
$upscope $end
$enddefinitions $end
#0
0!
bx "
#10
1!
b1x10 "
#20
b0011 "
#30
0!
"""


def test_no_clock_and_unknowns(run, tmp_path):
    vcd = write(tmp_path, "c.vcd", VCD)
    db = tmp_path / "c.db"
    code, out, _ = run("build", "--trace", vcd, "--out", db)
    assert "no clock found" in out
    assert run("value", "--db", db, "@15ns", "v")[1].strip() == \
        "top.v = 0b1x10 @15ns (since @10ns; before x)"
    # Until 10 ns v is x and a is 0: unknown, so neither holding nor counted.
    out = run("when", "--db", db, "v == 3 || a")[1]
    assert out.splitlines() == [
        "@10ns..30ns", "1 run, 21ns in all; unknown (x or z in an operand) for 10ns, not counted"]
    # 1x10 == 0011 is false, not unknown: a known bit already differs (as simulators do).
    out = run("when", "--db", db, "v == 3")[1]
    assert "unknown (x or z in an operand) for 10ns, not counted" in out


def test_no_index(run, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, _, err = run("status")
    assert code == 1 and "wave-scope build --trace FILE" in err


def test_enum_labels(run, tmp_path):
    # Verilator's FST carries acc's state_e; Icarus's VCD has no enum tables.
    db = tmp_path / "t.db"
    run("build", "--trace", FST, "--out", db)
    out = run("value", "--db", db, "@5", "state_q")[1]
    assert out.strip().endswith("state_q = EMIT (0x2) @5 (since @5; before SUM (0x1))")
    rec = json.loads(run("value", "--db", db, "@5", "state_q", "--json")[1])[0]
    assert rec["value"] == 2 and rec["label"] == "EMIT"
    by_label = run("when", "--db", db, "state_q == EMIT")[1]
    assert by_label == run("when", "--db", db, "state_q == 2")[1]
    assert by_label.startswith("@5..6  (2 cycles)")
    code, _, err = run("when", "--db", db, "state_q == NOPE")
    assert code == 1 and "NOPE: no such signal" in err


def test_show(run, indexed):
    _, db = indexed
    out = run("show", "--db", db, "@10..13", "cnt_q", "u_acc.acc_q")[1].splitlines()
    assert out[0].split() == ["cycle", "cnt_q", "u_acc.acc_q"]
    assert out[3].split() == ["@12", "0x9", "0x1a"]  # loaded at edge 12, as `value` says
    assert len(out) == 5
    # repeated rows fold: rst stays 0 once released (@1 in Icarus's run, @2 in Verilator's)
    out = run("show", "--db", db, "rst", "@0..9")[1].splitlines()
    assert out[-1].strip().endswith("..9  (no change)") and len(out) <= 5
    assert len(run("show", "--db", db, "rst", "@0..9", "--no-fold")[1].splitlines()) == 11
    # one cycle, and --json
    recs = json.loads(run("show", "--db", db, "cnt_q", "@12", "--json")[1])
    assert recs == [{"cycle": 12, "values": {"cnt_q": 9}}]
    code, _, err = run("show", "--db", db, "@1..2")
    assert code == 1 and "at least one signal" in err


def test_show_without_a_clock(run, tmp_path):
    db = tmp_path / "c.db"
    run("build", "--trace", write(tmp_path, "c.vcd", VCD), "--out", db)
    out = run("show", "--db", db, "v", "a")[1].splitlines()
    assert [ln.split() for ln in out] == [
        ["time", "v", "a"], ["@0ns", "x", "0"], ["@10ns", "0b1x10", "1"],
        ["@20ns", "0x3", "1"], ["@30ns", "0x3", "0"]]


def test_scopes(run, indexed):
    out = run("scopes", "--db", indexed[1])[1].splitlines()
    assert [ln.split()[0] for ln in out] == (["tb", "dut", "u_acc"] if "icarus" in indexed[0]
                                             else ["TOP", "top", "u_acc"])
    assert out[2].split()[1:] == ["11", "signals,", "1", "parameter"]
    assert len(run("scopes", "--db", indexed[1], "u_acc")[1].splitlines()) == 3


def test_ports(run, tmp_path):
    db = tmp_path / "t.db"
    run("build", "--trace", FST, "--out", db)
    out = run("ports", "--db", db, "u_acc", "@5")[1].splitlines()
    assert out[0] == "TOP.top.u_acc @5"
    assert out[1].split() == ["input", "clk", "0"]
    assert out[4].split() == ["output", "in_ready", "0"]
    assert out[9].split() == ["output", "out_data[7:0]", "0xa"]
    assert out[-1].strip() == "param   W = 8"
    assert run("ports", "--db", db, "@5", "u_acc")[1].splitlines() == out
    code, _, err = run("ports", "--db", db, "nope")
    assert code == 1 and "no such instance" in err


def test_ports_without_directions(run, tmp_path):
    db = tmp_path / "t.db"
    run("build", "--trace", os.path.join(FIXTURES, "icarus.vcd"), "--out", db)
    out = run("ports", "--db", db, "u_acc", "@5")[1].splitlines()
    assert "the trace has no directions" in out[0]
    assert ["port", "in_ready", "0"] in [ln.split() for ln in out]
    assert ["wire?", "out_data[7:0]", "0xa"] in [ln.split() for ln in out]


def test_robustness(run, tmp_path):
    db = tmp_path / "t.db"
    run("build", "--trace", FST, "--out", db)
    # a time past the end is an error; a range's end past the end is the end
    code, _, err = run("value", "--db", db, "@99999ns", "cnt_q")
    assert code == 1 and "after the end of the trace" in err
    assert run("show", "--db", db, "cnt_q", "@60..999")[0] == 0
    # json gives the cycle of since, and what a check at an edge saw
    rec = json.loads(run("value", "--db", db, "@125ns", "cnt_q", "--json")[1])[0]
    assert rec["since_cycle"] == 12 and rec["sampled_cycle"] == 11 and rec["sampled"] == 8
    # a corrupt index is a message, not a traceback
    junk = write(tmp_path, "junk.db", "not a database")
    code, _, err = run("status", "--db", junk)
    assert code == 1 and err.startswith("wave-scope:")


def test_stale_warning(run, tmp_path, capsys):
    import shutil
    vcd = tmp_path / "c.vcd"
    shutil.copy(os.path.join(FIXTURES, "icarus.vcd"), vcd)
    db = tmp_path / "c.db"
    run("build", "--trace", vcd, "--out", db)
    assert "warning" not in run("value", "--db", db, "@3", "u_acc.acc_q")[2]
    with open(vcd, "a") as f:
        f.write("\n")
    assert "warning: the trace changed" in run("value", "--db", db, "@3", "u_acc.acc_q")[2]


def test_builds_at_once(tmp_path):
    import subprocess
    import sys
    out = str(tmp_path / "same.db")
    procs = [subprocess.Popen([sys.executable, "-m", "hdl_scope.wave.cli", "build", "--trace", FST,
                               "--out", out], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
             for _ in range(4)]
    for p in procs:
        o, e = p.communicate()
        assert p.returncode == 0 and b"62 cycles" in o, e
    assert not list(tmp_path.glob("*.tmp"))


def test_a_trace_without_timescale_takes_ticks(run, tmp_path):
    vcd = tmp_path / "a.vcd"
    lines = ["$scope module t $end", "$var wire 1 ! clk $end", "$upscope $end",
             "$enddefinitions $end"]
    for k in range(8):
        lines += [f"#{k * 5}", f"{k % 2}!"]
    vcd.write_text("\n".join(lines + ["#40"]) + "\n")
    db = tmp_path / "a.db"
    run("build", "--trace", vcd, "--out", db)
    assert "no $timescale: give times as @Nt" in run("status", "--db", db)[1]
    assert "give its ticks: @15t" in run("value", "--db", db, "@15ns", "clk")[2]
    out = run("value", "--db", db, "@15t", "clk")[1].splitlines()
    assert out[0] == "t.clk = 1 @15t (since @1; before 0)"


def test_envelope(run, indexed):
    import hdl_scope.wave as wave_scope
    code, out, _ = run("value", "--db", indexed[1], "@5", "state_q", "--envelope")
    env = json.loads(out)
    assert code == 0 and env["tool"] == "wave-scope" and env["version"] == wave_scope.__version__
    assert env["command"] == "value" and env["exit"] == 0 and env["error"] is None
    assert env["records"][0]["signal"].endswith("state_q") and env["text"]
    code, out, err = run("value", "--db", indexed[1], "@5", "nope", "--envelope")
    env = json.loads(out)
    assert code == 1 and env["exit"] == 1 and "nope" in env["error"] and not err
    code, out, _ = run("check", "--db", indexed[1], "--envelope", "--fail", "in_valid")
    env = json.loads(out)
    assert code == 3 and env["exit"] == 3 and env["findings"] > 0
