import os

from conftest import FIXTURES

import wave_scope


def test_open_and_ask(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run = wave_scope.open(os.path.join(FIXTURES, "verilator.fst"))
    assert run.index == os.path.join(".wave-scope", "verilator_fst.db")
    assert run.value("u_acc.acc_q", "@12")["value"] == 0x1a
    assert run.value("state_q", "@5")["label"] == "EMIT"
    assert run.when("u_acc.out_valid && !out_ready")[0] == {"from": 5, "to": 5}
    assert run.check("in_valid && !in_ready |=> in_valid", "@2..")["failed"] == 2
    assert run.show(["cnt_q"], "@12..13") == [{"cycle": 12, "values": {"cnt_q": 9}},
                                               {"cycle": 13, "values": {"cnt_q": 9}}]
    assert run.cycle_at("@125ns") == 12
    # opened again: the index is reused
    mtime = os.path.getmtime(run.index)
    assert wave_scope.open(os.path.join(FIXTURES, "verilator.fst")).index == run.index
    assert os.path.getmtime(run.index) == mtime


def test_hint(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run = wave_scope.open(os.path.join(FIXTURES, "verilator.fst"))
    lines = run.hint("@125ns", ["u_acc.acc_q"])
    assert lines[0].endswith("value @12 u_acc.acc_q")
    assert lines[1].endswith("show @4..12 u_acc.acc_q")
    assert lines[-1].endswith("xcheck")
