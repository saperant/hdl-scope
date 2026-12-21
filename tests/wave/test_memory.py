"""why through a memory with no words in the trace, and through a combinational default a
later assignment overrides (two cases of the benchmark: fixtures/bench)."""

import json
import os

import pytest

from .conftest import FIXTURES

slang_scope = pytest.importorskip("slang_scope")
BENCH = os.path.join(FIXTURES, "bench")


def joined(run, tmp_path, case):
    tmp_path.mkdir(parents=True, exist_ok=True)
    where = os.path.join(BENCH, case)
    design = str(tmp_path / "design.db")
    slang_scope.Design.build([os.path.join(where, f) for f in sorted(os.listdir(where))
                              if f.endswith(".sv")] + ["--top", "top"], design)
    db = tmp_path / "t.db"
    run("build", "--trace", os.path.join(where, "sim.vcd"), "--out", db, "--index", design)
    return db


def test_a_read_of_a_memory_goes_to_the_word_and_its_write(run, tmp_path):
    db = joined(run, tmp_path, "fifo")
    out = run("why", "--db", db, "u_fifo.out_data", "@17", "--depth", "2")[1]
    assert "assign out_data = mem[rd_ptr_q];  [taken]" in out
    assert "reads @17: mem[2] = 0xb, rd_ptr_q = 0x2" in out
    assert "mem[wr_ptr_q] <= in_data;  [taken: the last write of this word]" in out
    assert "reads @14: in_data = 0xb, wr_ptr_q = 0x2" in out
    assert "if (in_valid): true  (in_valid = 1)" in out  # the bug: it should be push


def test_why_a_memory_word(run, tmp_path):
    db = joined(run, tmp_path, "fifo")
    out = run("why", "--db", db, "top.u_fifo.mem[2]", "@17")[1].splitlines()
    assert out[0].startswith("top.u_fifo.mem[2] = 0xb @17  (a memory word, not in the trace")
    rec = json.loads(run("why", "--db", db, "top.u_fifo.mem[2]", "@17", "--json")[1])[0]
    assert rec["value"] == 11 and rec["since"] == 15
    assert [(d["line"], d["cycle"]) for d in rec["drivers"]] == [(31, 14)]
    assert set(rec["drivers"][0]["reads"]) == {"top.u_fifo.in_data", "top.u_fifo.wr_ptr_q"}
    out = run("why", "--db", db, "top.u_fifo.mem[2]", "@1")[1]
    assert "no edge before @1 wrote it" in out


def test_a_default_that_a_later_assignment_overrides(run, tmp_path):
    db = joined(run, tmp_path, "arb")
    out = run("why", "--db", db, "u_arb.next", "@1")[1].splitlines()
    assert out[0] == "top.u_arb.next = 0x8 @1 (since @0; before 0x0)"
    assert out[1].startswith("  <? always_comb @1, ")  # the loop's, not next = '0
    assert out[1].endswith("next[(last_q + k) % N] = 1'b1;  [open: a condition is unknown]")
    out = run("why", "--db", db, "u_arb.next", "@1", "--all")[1]
    assert "next = '0;  [overridden: the signal does not have the value it assigns]" in out


def test_why_vs_a_passing_run_ends_where_the_runs_part(run, tmp_path):
    db = joined(run, tmp_path / "fail", "fifo")
    passing = joined(run, tmp_path / "pass", "fifo-pass")
    out = run("why", "--db", db, "top.data", "@17", "--vs", passing)[1].splitlines()
    assert out[0] == "top.data first differs @15: 0xb / 0x7 (passing)"
    assert "       mem[2] = 0xb / 0x7 (passing) @15" in out
    assert any(ln.endswith("fifo.sv:31: mem[wr_ptr_q] <= in_data;") for ln in out)
    assert "     same in both @14: wr_ptr_q = 0x2, in_data = 0xb, rst = 0, in_valid = 1" in out
    assert out[-1].endswith("fifo.sv:31 under if (in_valid): true")
    rec = json.loads(run("why", "--db", db, "top.data", "@17", "--vs", passing, "--json")[1])[0]
    assert rec["first_diff"] == 15
    assert [s["signal"] for s in rec["chain"]] == ["top.data", "top.u_fifo.out_data",
                                                   "top.u_fifo.mem[2]"]
    assert [p["line"] for p in rec["root"]["parted"]] == [31]
    out = run("why", "--db", db, "top.data", "@3", "--vs", passing)[1]
    assert "in both runs: no difference up to @3" in out
