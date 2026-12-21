"""Names as Icarus dumps them: memory words, generate scopes, a port and its net, its own
loop variables (icarus_mem.vcd from rtl/mem.sv); and a clock seen for a few cycles only."""

import os

from .conftest import FIXTURES, write

MEM = os.path.join(FIXTURES, "icarus_mem.vcd")


def test_memory_words_and_generate_scopes(run, tmp_path):
    db = tmp_path / "m.db"
    run("build", "--trace", MEM, "--out", db)
    names = run("signals", "--db", db, "--limit", "0")[1]
    assert "tb.dut.mem[1][7:0]" in names and "\\\\" not in names
    out = run("show", "--db", db, "mem[1]", "gen[1].p", "mem[1][3:0]", "@0..1")[1].splitlines()
    assert out[0].split() == ["cycle", "mem[1]", "gen[1].p", "mem[1][3:0]"]
    assert out[1].split() == ["@0", "0x4", "x", "0x4"]
    assert "no signal matches nothing_here" in run("signals", "--db", db, "nothing_here")[1]


def test_simulator_internals_left_out(run, tmp_path):
    db = tmp_path / "m.db"
    run("build", "--trace", MEM, "--out", db)
    out = run("xcheck", "--db", db)[1]
    assert "$ivl" not in out
    # two unreset registers that agree are still two signals
    assert "tb.dut.gen[0].p  x" in out and "tb.dut.gen[1].p  x" in out


def test_a_port_and_its_net_are_one_signal(run, tmp_path):
    db = tmp_path / "i.db"
    run("build", "--trace", os.path.join(FIXTURES, "icarus.vcd"), "--out", db)
    code, out, _ = run("value", "--db", db, "@5", "sum")  # tb.sum and tb.dut.sum
    assert code == 0 and out.startswith("tb.sum = 0xa @5")


def test_a_short_clock(run, tmp_path):
    vcd = write(tmp_path, "s.vcd", "$timescale 1ns $end\n$scope module t $end\n"
                "$var wire 1 ! clk $end\n$var wire 2 \" q [1:0] $end\n$upscope $end\n"
                "$enddefinitions $end\n#0\n0!\nb0 \"\n#5\n1!\n#10\n0!\nb1 \"\n#15\n1!\n"
                "#20\n0!\nb10 \"\n#25\n1!\n#30\n")
    out = run("build", "--trace", vcd, "--out", tmp_path / "s.db")[1]
    assert "3 cycles of t.clk" in out
