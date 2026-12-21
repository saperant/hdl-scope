"""The WaveDrom renderer: WaveJSON in, well-formed SVG out."""

import xml.etree.ElementTree as ET

import pytest

from hdl_scope import wavedrom as wd


def svg_texts(svg: str) -> list[str]:
    root = ET.fromstring(svg)
    return [t.text or "" for t in root.iter("{http://www.w3.org/2000/svg}text")]


def test_parse_json5_as_people_write_it():
    src = wd.parse("""{ signal: [ { name: 'clk', wave: "p..." }, // a comment
                       { name: 'd', wave: '=.=', data: ['a', 'b'], }, ] }""")
    assert src["signal"][0] == {"name": "clk", "wave": "p..."}
    assert src["signal"][1]["data"] == ["a", "b"]
    with pytest.raises(wd.WaveDromError):
        wd.parse("not json at all {")


def test_signal_diagram_has_names_labels_and_ticks():
    svg = wd.render({"signal": [{"name": "clk", "wave": "p...."},
                                ["grp", {"name": "bus", "wave": "x=.9|", "data": "A <B>"}],
                                {}, {"name": "v", "wave": "01zxhlud", "node": ".a"},
                                {"name": "w", "wave": "0", "node": ".b"}],
                     "edge": ["a-b @1 mark", "a~>b", "a-|->b"],
                     "head": {"text": "title", "tick": 3}, "foot": {"text": "foot"}})
    texts = svg_texts(svg)
    for want in ("clk", "bus", "grp", "A", "<B>", "title", "foot", "3", "4", "@1 mark"):
        assert want in texts
    assert "&lt;B&gt;" in svg  # escaped in the XML


def test_long_data_is_shortened_not_overflowing():
    svg = wd.render({"signal": [{"name": "d", "wave": "=", "data": ["a_very_long_label"]}]})
    assert "a_very_long_label" not in svg_texts(svg)


def test_reg_diagram_prints_numbers_as_bits():
    svg = wd.render({"reg": [{"bits": 4, "name": 5, "attr": [3, "x"]},
                             {"bits": 4, "name": "MODE", "type": 7}, {"bits": 8}],
                     "config": {"lanes": 2, "rowlabels": ["f", "a", "b"]}})
    texts = svg_texts(svg)
    assert texts.count("1") >= 2 and "MODE" in texts and "15" in texts and "f" in texts
    assert wd.REG_FILL[7] in svg


def test_assign_diagram_draws_gates_flops_and_domains():
    src = {"assign": [["q", ["DFF clk_a", ["&", "a", ["~", "b"]], "en"]],
                      ["r [1-flop]", ["DFF clk_b", "q"]],
                      ["y", ["|", ["^", "a", "b"], ["~&", "c", "d"], ["==", "e", "1"]]]]}
    svg = wd.render(src)
    texts = svg_texts(svg)
    for want in ("q", "r [1-flop]", "y", "clock clk_a", "clock clk_b", "==", "EN"):
        assert want in texts
    assert wd.DOMAIN_FILL[0] in svg and wd.DOMAIN_FILL[1] in svg


def test_render_rejects_what_is_not_a_diagram():
    with pytest.raises(wd.WaveDromError):
        wd.render({"nothing": []})
    with pytest.raises(wd.WaveDromError):
        wd.render({"assign": []})
