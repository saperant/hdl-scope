"""WaveDrom diagrams made from a trace (wave) and from a design (sv): their WaveJSON."""

import json
import os
import shutil

import pytest

from hdl_scope.core import schematic
from hdl_scope.sv import Design
from hdl_scope.wave import cli as wave_cli
from hdl_scope.wave import wavedrom as ww
from hdl_scope.wave.build import build
from hdl_scope.wave.diff import open_other
from hdl_scope.wave.trace import QueryError, Trace

HERE = os.path.dirname(__file__)
WAVE = os.path.join(HERE, "..", "wave", "fixtures")
CDC = os.path.join(HERE, "..", "sv", "fixtures", "cdc", "cdc_top.sv")


@pytest.fixture(scope="module")
def tr(tmp_path_factory):
    out = str(tmp_path_factory.mktemp("icarus") / "trace.db")
    build(os.path.join(WAVE, "icarus.vcd"), out)
    return Trace.open(out)


def lanes(src):
    return {lane["name"]: lane for lane in src["signal"] if isinstance(lane, dict) and lane}


def expand(lane):
    """The value label of each column of a bus lane, and the wave characters."""
    out, data, cur = [], iter(lane.get("data", [])), None
    for ch in lane["wave"]:
        if ch != ".":
            cur = next(data) if ch in "=23456789" else ch
        out.append(cur)
    return out


def test_timing_matches_the_cycle_values(tr):
    src = ww.timing(tr, ["in_valid", "acc_q"], "@4..12", marker="@6")
    ls = lanes(src)
    assert ls["clk"]["wave"] == "p" + "." * 8
    assert src["head"]["tick"] == 4
    from hdl_scope.wave.query import show
    rows = show(tr, ["in_valid", "acc_q"], "@4..12", "hex", 0, fold=False).lines[1:]
    acc = [r.split()[2] for r in rows]
    assert [f"0x{v}" for v in expand(ls["acc_q"])] == acc
    assert [v for v in expand(ls["in_valid"])] == [r.split()[1] for r in rows]
    assert src["edge"] == ["A-B @6"] and ls["clk"]["node"][2] == "A"


def test_timing_refuses_a_range_too_long_and_a_marker_outside(tr, monkeypatch):
    monkeypatch.setattr(ww, "MAX_CYCLES", 20)
    with pytest.raises(QueryError, match="up to 20"):
        ww.timing(tr, ["acc_q"], "@0..40")
    with pytest.raises(QueryError, match="outside"):
        ww.timing(tr, ["acc_q"], "@4..8", marker="@20")


def test_diff_lanes_mark_the_first_difference_red(tr, tmp_path):
    other = open_other(tr, os.path.join(WAVE, "icarus_mutant.vcd"), str(tmp_path / "t.db"))
    src, first = ww.diff_timing(tr, other, ["u_acc.acc_q"], "hex", ("good", "bad"))
    assert first == 11
    ls = lanes(src)
    good, bad = ls["u_acc.acc_q (good)"], ls["u_acc.acc_q (bad)"]
    assert "9" not in good["wave"] and "9" in bad["wave"]
    col = first - src["head"]["tick"]
    assert bad["wave"][col] == "9"
    assert "first difference @11" in src["edge"][0]


def test_bits_against_another_run_names_the_bit(tr, tmp_path):
    other = open_other(tr, os.path.join(WAVE, "icarus_mutant.vcd"), str(tmp_path / "t.db"))
    r, src = ww.bits(tr, "acc_q", "@11", other, ("good", "bad"), None, None, "hex")
    differs = [x for x in r.records if x["differs"]]
    assert [(x["hi"], x["lo"]) for x in differs] == [(1, 1)]
    assert r.findings == 1
    assert sum(f["bits"] for f in src["reg"]) == 8
    assert [f for f in src["reg"] if f.get("type") == 7][0]["attr"] == [1, 0]


def test_bits_with_fields(tr):
    r, src = ww.bits(tr, "acc_q", "@12", None, ("a", "b"), "hi:7:4, lo:3:0", None, "hex")
    assert [(x["field"], x["a"]) for x in r.records] == [("hi", 1), ("lo", 10)]
    assert [f["name"] for f in src["reg"]] == ["lo", "hi"]
    with pytest.raises(QueryError):
        ww.parse_fields("x:9:0", 8)
    assert ww.parse_fields("en[0] mode[3:1]", 8) == [("mode", 3, 1), ("en", 0, 0)]


def test_cli_prints_wavejson_and_writes_svg(tr, tmp_path, capsys):
    db = tr.meta.get("db") or None
    code = wave_cli.main(["export", "--db", _db(tr), "acc_q", "@2..6", "--wavedrom", "-"])
    assert code == 0
    src = json.loads(capsys.readouterr().out)
    assert "signal" in src
    svg = tmp_path / "d.svg"
    assert wave_cli.main(["export", "--db", _db(tr), "acc_q", "@2..6", "--wavedrom",
                          str(svg)]) == 0
    assert svg.read_text().startswith("<svg")
    del db


def _db(tr):
    return tr.con.execute("PRAGMA database_list").fetchone()[2]


@pytest.fixture(scope="module")
def cdc(tmp_path_factory):
    from hdl_scope.sv import cli
    d = tmp_path_factory.mktemp("cdc")
    shutil.copy(CDC, d / "cdc_top.sv")
    here = os.getcwd()
    os.chdir(d)
    try:
        assert cli.run(["build", "--top", "cdc_top", "cdc_top.sv"]) == 0
        yield Design.open(".slang-scope/index.db")
    finally:
        os.chdir(here)


def test_schematic_of_a_flop_with_logic_and_an_enable(cdc):
    s = schematic.signal(cdc, "cdc_top.flag_q")
    assert s.items == [["flag_q", ["DFF clk_b", ["&", "req_a_q", "a_q[0]"]]]]
    s = schematic.signal(cdc, "cdc_top.b_q")
    assert s.items[0][1] == ["DFF clk_b", "a_q", "req_b"]  # the reset branch is left out
    assert s.lines == ["b_q <= DFF@clk_b(a_q, en: req_b)"]


def test_schematic_of_comb_logic_and_several_assignments(cdc):
    assert schematic.signal(cdc, "cdc_top.loop_o", 1).items[0][1] == ["^", "l1", "selfy"]
    s = schematic.signal(cdc, "cdc_top.loop_o", 2)
    tree = s.items[0][1]
    assert tree[0] == "^" and tree[1] == ["&", "l2", "en"]
    assert tree[2][0] == "MUX" and ["|", "selfy", "din[2]"] in tree[2]


def test_cdc_diagram_has_both_sides_of_each_crossing(cdc):
    found = [c for c in cdc.crossings() if c.kind != "sync"]
    s = schematic.crossings(cdc, found)
    outs = [i[0] for i in s.items]
    assert "one_q [1-flop]" in outs and "req_a_q" in outs and "flag_q [logic]" in outs
    clocks = {i[0]: i[1][0] for i in s.items}
    assert clocks["req_a_q"] == "DFF clk_a" and clocks["one_q [1-flop]"] == "DFF clk_b"
    from hdl_scope import wavedrom
    assert wavedrom.render(s.wavejson()).startswith("<svg")
