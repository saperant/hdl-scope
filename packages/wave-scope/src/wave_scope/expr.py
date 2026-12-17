"""Conditions over signals for `when`: a small part of Verilog's expression language.

    expr   := or
    or     := and ('||' and)*
    and    := not ('&&' not)*
    not    := '!' not | cmp
    cmp    := bits (('=='|'!='|'<'|'<='|'>'|'>=') bits)?
    bits   := sum (('&'|'|'|'^') sum)*
    sum    := unary (('+'|'-') unary)*
    unary  := '~' unary | atom
    atom   := NUMBER | NAME | '(' expr ')'

A NAME is a signal as every command takes it, a bit select included (top.u.bus[7:0]).
NUMBER: 42, 0x2a, 0b101010, 8'h2a, 'd42. A value with an x or z bit is unknown, and so is
everything computed from it, except that false && unknown is false and true || unknown is
true. A condition holds where it is known and not zero.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .trace import QueryError, Trace, Var
from .values import Value

TOKEN = re.compile(r"""
    \s*(?:
      (?P<num>\d*'[sS]?[hHdDbBoO][0-9a-fA-F_xXzZ?]+|0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d+)
    | (?P<op>==|!=|<=|>=|&&|\|\||[()!~<>&|^+-])
    | (?P<name>[A-Za-z_$\\][\w$.*?]*(?:\[[^\]]*\][\w$.*?]*)*)
    )""", re.VERBOSE)


@dataclass
class Num:
    value: int | None


@dataclass
class Sig:
    name: str
    var: Var | None = None
    const: int | None = None  # an enum label, read as its value


@dataclass
class Op:
    op: str
    args: list


def _number(text: str) -> int | None:
    t = text.replace("_", "")
    if "'" in t:
        _, _, rest = t.partition("'")
        rest = rest.lstrip("sS")
        base = {"h": 16, "d": 10, "b": 2, "o": 8}[rest[0].lower()]
        digits = rest[1:]
        if any(c in digits.lower() for c in "xz?"):
            return None
        return int(digits, base)
    if t[:2].lower() == "0x":
        return int(t[2:], 16)
    if t[:2].lower() == "0b":
        return int(t[2:], 2)
    return int(t)


def tokenize(text: str) -> list[tuple[str, str]]:
    pos, out = 0, []
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise QueryError(f"cannot read the condition at: {text[pos:].strip()!r}")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, tokens):
        self.t = tokens
        self.i = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, op: str | None = None):
        kind, val = self.peek()
        if op is not None and val != op:
            raise QueryError(f"expected {op!r}, found {val or 'the end'!r}")
        self.i += 1
        return kind, val

    def binary(self, ops, sub: Callable):
        left = sub()
        while self.peek()[0] == "op" and self.peek()[1] in ops:
            _, op = self.take()
            left = Op(op, [left, sub()])
        return left

    def expr(self):
        return self.binary(("||",), lambda: self.binary(("&&",), self.not_))

    def not_(self):
        if self.peek() == ("op", "!"):
            self.take()
            return Op("!", [self.not_()])
        return self.cmp()

    def cmp(self):
        left = self.bits()
        if self.peek()[0] == "op" and self.peek()[1] in ("==", "!=", "<", "<=", ">", ">="):
            _, op = self.take()
            return Op(op, [left, self.bits()])
        return left

    def bits(self):
        return self.binary(("&", "|", "^"), self.sum)

    def sum(self):
        return self.binary(("+", "-"), self.unary)

    def unary(self):
        if self.peek() == ("op", "~"):
            self.take()
            return Op("~", [self.unary()])
        return self.atom()

    def atom(self):
        kind, val = self.peek()
        if kind == "num":
            self.take()
            return Num(_number(val))
        if kind == "name":
            self.take()
            return Sig(val)
        if val == "(":
            self.take()
            e = self.expr()
            self.take(")")
            return e
        raise QueryError(f"expected a signal, a number or '(', found {val or 'the end'!r}")


def parse(text: str):
    p = _Parser(tokenize(text))
    e = p.expr()
    if p.i != len(p.t):
        raise QueryError(f"unexpected {p.t[p.i][1]!r} in the condition")
    return e


def signals(e) -> list[Sig]:
    if isinstance(e, Sig):
        return [e]
    if isinstance(e, Op):
        return [s for a in e.args for s in signals(a)]
    return []


def bind(e, trace: Trace) -> list[Var]:
    """Resolve the names to signals; a name that is no signal may be an enum label."""
    out = []
    labels = []
    for s in signals(e):
        try:
            s.var = trace.one(s.name)
        except QueryError as err:
            if trace.enums and "." not in s.name and "[" not in s.name \
                    and "no such signal" in str(err):
                labels.append((s, err))
                continue
            raise
        out.append(s.var)
    for s, err in labels:
        val = trace.enum_value(s.name, [v.sid for v in out])
        if val is None:
            raise err
        s.const = val
    return out


def _known(v: Value | None) -> int | None:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    return None  # unknown bits, a real or a string


def evaluate(e, env: dict[str, Value | None]) -> int | None:
    """The value of the expression, None when unknown."""
    if isinstance(e, Num):
        return e.value
    if isinstance(e, Sig):
        if e.var is None:
            return e.const
        return _known(env.get(e.var.shown))
    op = e.op
    if op == "&&":
        a, b = evaluate(e.args[0], env), evaluate(e.args[1], env)
        if a == 0 or b == 0:
            return 0
        return None if a is None or b is None else 1
    if op == "||":
        a, b = evaluate(e.args[0], env), evaluate(e.args[1], env)
        if a or b:
            return 1
        return None if a is None or b is None else 0
    vals = [evaluate(a, env) for a in e.args]
    if any(v is None for v in vals):
        return None
    if op == "!":
        return int(not vals[0])
    if op == "~":
        w = _width(e.args[0])
        return ~vals[0] & ((1 << w) - 1) if w else ~vals[0]
    a, b = vals
    return {
        "==": lambda: int(a == b), "!=": lambda: int(a != b), "<": lambda: int(a < b),
        "<=": lambda: int(a <= b), ">": lambda: int(a > b), ">=": lambda: int(a >= b),
        "&": lambda: a & b, "|": lambda: a | b, "^": lambda: a ^ b,
        "+": lambda: a + b, "-": lambda: a - b,
    }[op]()


def _width(e) -> int | None:
    if isinstance(e, Sig) and e.var is not None:
        return e.var.bits
    if isinstance(e, Op) and e.op in ("&", "|", "^", "~"):
        ws = [w for w in map(_width, e.args) if w]
        return max(ws) if ws else None
    return None
