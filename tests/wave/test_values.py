import pytest

from hdl_scope.wave.values import Text, decode, encode, fmt, select


@pytest.mark.parametrize("v,width", [
    (0, 8), (0xB, 8), (0xBEEF, 16), (1 << 69 | 1, 70), (1, 1), ("01x0", 4), ("zzzz", 4),
    (1.5, None), (Text("hello"), None)])
def test_round_trip(v, width):
    assert decode(encode(v, width)) == v


def test_hex_starting_with_a_tag_letter_is_a_number():
    # 0xb was once stored as "b" and read back as a bit string.
    assert decode(encode(0xB, 8)) == 0xB
    assert fmt(decode(encode(0xB, 8)), 8) == "0xb"


def test_short_bit_strings_are_extended_as_verilog_does():
    assert decode(encode("x1", 4)) == "xxx1"
    assert decode(encode("1x", 4)) == "001x"
    assert decode(encode("0101", 4)) == 5


def test_fmt():
    assert fmt(1, 1) == "1"
    assert fmt("x", 1) == "x"
    assert fmt(0x3F, 8) == "0x3f"
    assert fmt(0x3F, 8, "dec") == "63"
    assert fmt(5, 4, "bin") == "0b0101"
    assert fmt("xxxx", 4) == "x"
    assert fmt("01x0", 4) == "0b01x0"
    assert fmt(None, 8) == "(none)"


def test_select():
    assert select(0b1101_0110, 8, 7, 4) == 0b1101
    assert select(0b1101_0110, 8, 1, 1) == 1
    assert select("01x0", 4, 3, 2) == 1  # known bits of a partly unknown value are a number
    assert select("01x0", 4, 1, 0) == "x0"
