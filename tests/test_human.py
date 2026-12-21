"""For people at a terminal: color, doctor, and the skill shipped with the package."""

import os

from hdl_scope import cli, color, doctor


def test_color_only_at_a_terminal(monkeypatch):
    class Tty:
        def isatty(self):
            return True

    monkeypatch.delenv("HDL_SCOPE_COLOR", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert color.enabled(Tty())
    assert not color.enabled(open(os.devnull, "w"))
    monkeypatch.setenv("NO_COLOR", "1")
    assert not color.enabled(Tty())
    monkeypatch.setenv("HDL_SCOPE_COLOR", "always")
    assert color.enabled(open(os.devnull, "w"))


def test_paint_marks_what_was_taken():
    line = "  <- always_ff posedge clk @2, rtl/fifo.sv:36: count_q <= count_q - 1;  [taken]"
    got = color.paint(line)
    assert got.startswith("  " + color.GREEN + "<-")
    assert color.CYAN + "rtl/fifo.sv:36" + color.RESET in got
    assert "[" + color.GREEN + "taken" + color.RESET + "]" in got
    assert color.paint("       if (rst): false  (rst = 0)").endswith(
        ": " + color.RED + "false" + color.RESET + "  (rst = 0)")
    assert color.paint("  -- assign x = y;  [not taken]") == \
        "  " + color.DIM + "-- assign x = y;  [not taken]" + color.RESET
    plain = "top.x = 0x1 @3 (since @1)"
    assert color.paint(plain) == plain


def test_doctor(capsys):
    code = cli.run(["doctor"])
    out = capsys.readouterr().out
    assert code == 0
    assert "SystemVerilog (pyslang)" in out and "traces: VCD, FST, GHW" in out
    assert out.splitlines()[0].startswith("ok      hdl-scope")


def test_skill_print_and_install(capsys, tmp_path):
    assert cli.run(["skill"]) == 0
    text = capsys.readouterr().out
    assert text.startswith("---\nname: hdl-scope\n")
    assert cli.run(["skill", "--install", str(tmp_path)]) == 0
    assert (tmp_path / "hdl-scope" / "SKILL.md").read_text() == text
    assert text == doctor.skill_text()
