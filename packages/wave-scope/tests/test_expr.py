import pytest

from wave_scope import expr as ex
from wave_scope.trace import QueryError, Var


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
