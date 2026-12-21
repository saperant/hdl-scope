"""Signal values: how the index stores them and how they are printed.

A value in Python is an int (every bit known), a str of 0 1 x z (most significant bit
first, some bit unknown), a float (a real) or a Text (a string variable).
"""

from __future__ import annotations

Value = int | str | float


class Text(str):
    """The value of a string variable, kept apart from a vector with unknown bits."""


def encode(v: object, width: int | None) -> str:
    if isinstance(v, bool):
        v = int(v)
    if isinstance(v, int):
        return format(v, "x")
    if isinstance(v, float):
        return "r" + repr(v)
    s = str(v)
    if width and s and set(s.lower()) <= set("01xzuwlh-"):
        s = s.lower()
        if set(s) <= {"0", "1"}:
            return format(int(s, 2), "x")
        bits = s.translate(str.maketrans("uwlh-", "xx01x"))
        if len(bits) < width:  # extended as Verilog does: x and z by themselves, else 0
            bits = (bits[0] if bits[0] in "xz" else "0") * (width - len(bits)) + bits
        return "u" + bits
    return "s" + s


def decode(s: str) -> Value:
    tag = s[0]
    if tag == "u":
        return s[1:]
    if tag == "r":
        return float(s[1:])
    if tag == "s":
        return Text(s[1:])
    return int(s, 16)


def is_known(v: Value) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def fmt(v: Value | None, width: int | None, radix: str = "hex") -> str:
    """A value as the output prints it: 1-bit as 0/1/x/z, vectors as 0x.., 0b.. or decimal."""
    if v is None:
        return "(none)"
    if isinstance(v, Text):
        return repr(str(v))
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        if width == 1 or len(v) == 1:
            return v
        if set(v) == {"x"}:
            return "x"
        if set(v) == {"z"}:
            return "z"
        return "0b" + v
    if width == 1:
        return str(v)
    if radix == "dec":
        return str(v)
    if radix == "bin":
        return "0b" + format(v, "b").zfill(width or 1)
    return "0x" + format(v, "x")


def select(v: Value, width: int | None, hi: int, lo: int) -> Value:
    """Bits hi..lo of a value (bit 0 the least significant)."""
    if isinstance(v, int) and not isinstance(v, bool):
        return (v >> lo) & ((1 << (hi - lo + 1)) - 1)
    if isinstance(v, str) and not isinstance(v, Text):
        w = len(v)
        if hi >= w:
            return "x" * (hi - lo + 1)
        bits = v[w - 1 - hi: w - lo]
        return int(bits, 2) if set(bits) <= {"0", "1"} else bits
    raise ValueError("a bit select needs a vector")
