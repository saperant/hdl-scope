import pytest

from hdl_scope.wave import expr as ex
from hdl_scope.wave.trace import QueryError, Var


def ev(text, **env):
    e = ex.parse(text)
    for s in ex.signals(e):
        s.var = Var(s.name, 8, "wire", 0)
    return ex.evaluate(e, env)


@pytest.mark.parametrize("text,value", [
    ("42", 42), ("0x2a", 42), ("0b101010", 42), ("8'h2a", 42), ("'d42", 42), ("8'b0010_1010", 42),
    ("1 + 2 == 3", 1), ("!0 && 1", 1), ("1 || 0 && 0", 1), ("(1 || 0) && 0", 0),
    ("6 & 3 | 8", 10), ("3 < 4", 1), ("4 >= 5", 0), ("~0 & 255", 255)])
def test_constants(text, value):
    assert ev(text) == value


def test_signals_and_unknowns():
    assert ev("a == 3", a=3) == 1
    assert ev("a == 3", a="x011") is None
    assert ev("a == 3 && b", a="x011", b=0) == 0  # false && unknown is false
    assert ev("a == 3 || b", a="x011", b=1) == 1  # true || unknown is true
    assert ev("!a", a="xxxx") is None


def test_names_with_selects_and_paths():
    e = ex.parse("top.u_acc.bus[7:4] == 4'hf && gen[0].u.x")
    assert [s.name for s in ex.signals(e)] == ["top.u_acc.bus[7:4]", "gen[0].u.x"]


@pytest.mark.parametrize("bad", ["a ==", "(a", "a b", "8'hzz +", "a @ b"])
def test_errors(bad):
    with pytest.raises(QueryError):
        ex.parse(bad)


@pytest.mark.parametrize("text,value", [
    # precedence as in Verilog: == binds tighter than &, unary ! tighter than ==
    ("6 & 3 == 3", 0), ("!0 == 1", 1), ("1 ? 5 : 7", 5), ("0 ? 5 : 7", 7),
    ("2 * 3 + 1", 7), ("7 / 2", 3), ("7 % 4", 3), ("1 << 4", 16), ("16 >> 2", 4),
    ("-8 >>> 1", -4), ("8'hf0 >>> 4", 0x0f), ("$signed(4'hf) >>> 1", -1),
    ("&4'hf", 1), ("&4'he", 0), ("|4'h0", 0), ("^4'b0111", 1), ("~^4'b0111", 0),
    ("{4'h1, 4'h2}", 0x12), ("{2{4'ha}}", 0xaa), ("{4'h1, 4'h2} == 8'h12", 1),
    # widths: an 8-bit sum wraps in an 8-bit context only
    ("8'hff + 8'h1", 0), ("8'hff + 8'h1 == 9'h100", 1), ("8'hff + 1", 0x100),
    ("-1 < 0", 1), ("8'hff < 0", 0), ("$signed(8'hff) < 0", 1), ("$signed(8'hff) < 8'h0", 0), ("$signed(8'hff) < 8'sd0", 1),
    ("$countones(8'hf1)", 5), ("$onehot(8'h10)", 1), ("$onehot(8'h11)", 0), ("$onehot0(0)", 1),
    ("4'b10x1 === 4'b10x1", 1), ("4'b10x1 === 4'b1011", 0), ("4'b10x1 !== 4'b10z1", 1),
    ("$isunknown(4'b10x1)", 1), ("$isunknown(4'b1001)", 0)])
def test_operators(text, value):
    assert ev(text) == value


def test_four_state():
    assert ev("a & 8'h0f", a="1111xxxx") is None
    assert ev("(a & 8'hf0) == 8'hf0", a="1111xxxx") == 1  # the x bits are masked off
    assert ev("a == 8'h0f", a="1111xxxx") == 0  # known bits already differ
    assert ev("a + 1", a="0000000x") is None
    assert ev("a === 8'hxx", a="xxxxxxxx") == 1
    assert ev("a === 'x", a="xxxxxxxx") == 1
    assert ev("a === 'z", a="xxxxxxxx") == 0
    assert ev("a === 'z", a="zzzzzzzz") == 1
    assert ev("|a", a="0001x000") == 1  # a known 1 decides an or
    e = ex.parse("a")
    e.var = Var("a", 8, "wire", 0)
    assert ex.truth(e, {"a": "0001x000"}) == 1  # a known 1 bit: the condition holds


def test_over_cycles():
    hist = {"a": [0, 1, 1, 0, 5]}

    def at(k, text="{$past(a, 2) == 1, $stable(a), $fell(a), $rose(a)}"):
        e = ex.parse(text)
        for s in ex.signals(e):
            s.var = Var("a", 8, "wire", 0)
        env = ex.Env({"a": hist["a"][k]},
                     lambda n, b: hist[n][k - b] if k - b >= 0 else None)
        return ex.evaluate(e, env)
    # k=2: stable; k=3: fell, past 2 == 1; k=4: changed (bit 0 rose), past 2 == 1
    assert [at(k) for k in range(2, 5)] == [4, 2 | 8, 1 | 8]
    assert at(1, "$rose(a)") == 1
    assert at(1, "$past(a, 2)") is None  # before the run: unknown
    assert ex.depth(ex.parse("$past($past(a), 2) + $rose(b)")) == 3
