import os

import hdl_scope.wave as wave_scope

from .conftest import FIXTURES


def test_open_and_ask(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run = wave_scope.open(os.path.join(FIXTURES, "verilator.fst"), index_dir=str(tmp_path))
    assert os.path.dirname(run.index) == str(tmp_path)
    assert os.path.basename(run.index).startswith("verilator_fst-")
    assert run.value("u_acc.acc_q", "@12")["value"] == 0x1a
    assert run.value("state_q", "@5")["label"] == "EMIT"
    assert run.when("u_acc.out_valid && !out_ready")[0] == {"from": 5, "to": 5}
    assert run.check("in_valid && !in_ready |=> in_valid", "@2..")["failed"] == 2
    assert run.show(["cnt_q"], "@12..13") == [{"cycle": 12, "values": {"cnt_q": 9}},
                                               {"cycle": 13, "values": {"cnt_q": 9}}]
    assert run.cycle_at("@125ns") == 12
    # opened again: the index is reused
    mtime = os.path.getmtime(run.index)
    assert wave_scope.open(os.path.join(FIXTURES, "verilator.fst"),
                           index_dir=str(tmp_path)).index == run.index
    assert os.path.getmtime(run.index) == mtime


def test_hint(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run = wave_scope.open(os.path.join(FIXTURES, "verilator.fst"), index_dir=str(tmp_path))
    # 125 ns is rising edge 12: a check there sampled cycle 11
    assert run.sampled_cycle("@125ns") == 11 and run.cycle_at("@125ns") == 12
    assert run.sampled_cycle(125000, "ps") == 11 and run.sampled_cycle("@124ns") == 11
    lines = run.hint("@125ns", ["u_acc.acc_q", "nope"])
    assert lines[0] == f"wave-scope value --db {run.index} @11 TOP.top.u_acc.acc_q"
    assert lines[1].endswith("show --db " + run.index + " @3..11 TOP.top.u_acc.acc_q")
    assert lines[-1].endswith("xcheck --db " + run.index)
    # every line runs as printed
    import shlex

    from hdl_scope.wave import cli
    for line in lines:
        assert cli.main(shlex.split(line)[1:]) == 0, line


def test_errors_and_parallel_opens(tmp_path):
    import pytest
    with pytest.raises(wave_scope.Error):
        wave_scope.open(str(tmp_path / "missing.vcd"))
    bad = tmp_path / "bad.vcd"
    bad.write_text("$timescale 1ns $end\n$scope module t $end\n$var wire 1 ! a")
    with pytest.raises(wave_scope.BuildError):
        wave_scope.open(str(bad), index_dir=str(tmp_path))
    assert not list(tmp_path.glob("*.tmp"))
    # the same trace name in several folders, opened at once: an index each
    paths = []
    for k in range(6):
        d = tmp_path / f"run{k}"
        d.mkdir()
        src = open(os.path.join(FIXTURES, "icarus.vcd")).read()
        (d / "dump.vcd").write_text(src.replace("$enddefinitions", f"$comment {k} $end\n"
                                                                   "$enddefinitions"))
        paths.append(str(d / "dump.vcd"))
    import subprocess
    import sys
    code = "import sys, hdl_scope.wave as w; print(w.open(sys.argv[1]).index)"
    procs = [subprocess.Popen([sys.executable, "-c", code, p], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) for p in paths]
    idx = []
    for p in procs:
        o, e = p.communicate()
        assert p.returncode == 0, e
        idx.append(o.strip())
    assert len(set(idx)) == 6 and all(os.path.dirname(i).startswith(str(tmp_path)) for i in idx)


def test_diff_and_txn_from_python(tmp_path):
    import os

    import hdl_scope.wave as wave_scope

    from .conftest import FIXTURES
    run = wave_scope.open(os.path.join(FIXTURES, "icarus.vcd"), index_dir=str(tmp_path))
    recs = run.diff(os.path.join(FIXTURES, "icarus_mutant.vcd"))
    assert recs[0]["cycle"] == 11 and recs[0]["signal"].endswith("u_acc.acc_q")
    xs = run.txn("u_acc.in")
    assert xs[0]["index"] == 0 and "in_data" in xs[0]["data"]
    assert run.txn(None)
