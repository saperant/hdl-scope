"""Conditions over signals for `when`: Verilog's expressions, with its widths and 4-state rules.

Precedence, lowest first (as in Verilog):

    ?:  ||  &&  |  ^ ~^  &  == != === !==  < <= > >=  << >> <<< >>>  + -  * / %
    unary: ! ~ - + & | ^ ~& ~| ~^
    primary: NUMBER | NAME | NAME '(' args ')' | '(' expr ')' | '{' expr, ... '}'
             | '{' N '{' expr, ... '}' '}'

A NAME is a signal as every command takes it, a bit select included (top.u.bus[7:0]), or an
enum label of the trace. NUMBER: 42, 0x2a, 0b101010, 8'h2a, 'd42, 4'b10x1, 'x, 'z, '0, '1.

Widths are Verilog's: an operand is extended to the width of the expression around it
(sign-extended when every operand is signed), so 8-bit `a + b` wraps only in an 8-bit
context, and an unsized decimal is 32 bits and signed. A bit that is x or z makes an
arithmetic result x, a comparison x unless known bits already differ, and spreads through
bitwise operators bit by bit. `===` and `!==` compare x and z as values.

Functions: $signed, $unsigned, $isunknown, $onehot, $onehot0, $countones, and over cycles
$past(e[, n]), $rose, $fell, $stable, $changed. A condition holds where it has a known 1 bit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .trace import QueryError, Trace, Var
from .values import Text, Value

TOKEN = re.compile(r"""
    \s*(?:
      (?P<num>\d*\s*'[sS]?[hHdDbBoO]\s*[0-9a-fA-F_xXzZ?]+|'[01xXzZ](?![\w])
              |0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*)
    | (?P<op>===|!==|<<<|>>>|==|!=|<=|>=|&&|\|\||<<|>>|~&|~\||~\^|\^~|[()!~<>&|^+\-*/%?:{},])
    | (?P<name>[A-Za-z_$\\][\w$.*?]*(?:\[[^\]]*\][\w$.*?]*)*)
    )""", re.VERBOSE)

TEMPORAL = {"$past", "$rose", "$fell", "$stable", "$changed"}
FUNCTIONS = TEMPORAL | {"$signed", "$unsigned", "$isunknown", "$onehot", "$onehot0",
                        "$countones"}


# ---- four-state values ---------------------------------------------------------------------

@dataclass(frozen=True)
class V:
    """A w-bit value: v the known bits, u the unknown ones (x or z), z the z ones (in u)."""
    v: int
    u: int
    w: int
    s: bool = False
    z: int = 0

    @property
    def mask(self) -> int:
        return (1 << self.w) - 1

    @property
    def known(self) -> bool:
        return not self.u

    def int(self) -> int:
        if self.s and self.v >> (self.w - 1) & 1:
            return self.v - (1 << self.w)
        return self.v

    def truth(self) -> int | None:
        if self.v:
            return 1
        return None if self.u else 0


def X(w: int) -> V:
    return V(0, (1 << w) - 1, w)


def ext(a: V, w: int, signed: bool) -> V:
    """a at width w: truncated, or extended with its sign bit (signed) or zeros."""
    if w <= a.w:
        m = (1 << w) - 1
        return V(a.v & m, a.u & m, w, signed, a.z & m)
    top = a.w - 1
    fill = ((1 << w) - 1) ^ a.mask
    v, u, z = a.v, a.u, a.z
    if signed:
        if u >> top & 1:
            u |= fill
            z |= fill if z >> top & 1 else 0
        elif v >> top & 1:
            v |= fill
    return V(v, u, w, signed, z)


def from_value(val: Value | None, width: int | None) -> V:
    if val is None:
        return X(width or 1)
    if isinstance(val, bool):
        val = int(val)
    if isinstance(val, int):
        w = width or max(val.bit_length(), 1)
        return V(val & ((1 << w) - 1), 0, w)
    if isinstance(val, str) and not isinstance(val, Text):
        w = width or len(val)
        bits = val[-w:].rjust(w, val[0] if val[0] in "xz" else "0")
        v = u = z = 0
        for c in bits:
            v, u, z = v << 1, u << 1, z << 1
            if c == "1":
                v |= 1
            elif c in "xz":
                u |= 1
                z |= c == "z"
        return V(v, u, w, False, z)
    return X(width or 1)  # a real or a string: no bits to compare


# ---- syntax ---------------------------------------------------------------------------------

@dataclass
class Num:
    value: V
    sized: bool = True
    fill: str | None = None  # '0 '1 'x 'z: every bit, at whatever width the context has


@dataclass
class Sig:
    name: str
    var: Var | None = None
    const: int | None = None  # an enum label, read as its value


@dataclass
class Op:
    op: str
    args: list


@dataclass
class Call:
    fn: str
    args: list
    n: int = 1  # $past's count of cycles


def _number(text: str) -> Num:
    t = text.replace("_", "").replace(" ", "")
    if re.fullmatch(r"'[01xXzZ]", t):
        c = t[1].lower()
        return Num(from_value(c, 1), True, c)
    if "'" in t:
        size, _, rest = t.partition("'")
        signed = rest[:1] in "sS"
        rest = rest.lstrip("sS")
        base = {"h": 16, "d": 10, "b": 2, "o": 8}[rest[0].lower()]
        digits = rest[1:].lower().replace("?", "z")
        if base == 10:
            if any(c in digits for c in "xz"):
                if len(digits) != 1:
                    raise QueryError(f"{text}: a decimal number with x or z is one digit")
                bits = digits
            else:
                n = int(digits)
                bits = format(n, "b")
        else:
            per = {16: 4, 8: 3, 2: 1}[base]
            bits = "".join(c * per if c in "xz" else format(int(c, base), "b").zfill(per)
                           for c in digits)
        w = int(size) if size else 32
        if w < 1:
            raise QueryError(f"{text}: a width of at least 1")
        lead = bits[0] if bits[0] in "xz" else "0"
        bits = bits[-w:].rjust(w, lead)
        val = from_value(bits, w)
        return Num(V(val.v, val.u, w, signed, val.z), bool(size))
    if t[:2].lower() == "0x":
        n = int(t[2:], 16)
        return Num(V(n, 0, max(32, n.bit_length())), False)
    if t[:2].lower() == "0b":
        n = int(t[2:], 2)
        return Num(V(n, 0, max(32, n.bit_length())), False)
    n = int(t)
    return Num(V(n, 0, max(32, n.bit_length() + 1), True), False)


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


BINARY = [("||",), ("&&",), ("|",), ("^", "~^", "^~"), ("&",), ("==", "!=", "===", "!=="),
          ("<", "<=", ">", ">="), ("<<", ">>", "<<<", ">>>"), ("+", "-"), ("*", "/", "%")]
UNARY = ("!", "~", "-", "+", "&", "|", "^", "~&", "~|", "~^", "^~")


class _Parser:
    def __init__(self, tokens):
        self.t = tokens
        self.i = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def is_op(self, *ops) -> bool:
        k, v = self.peek()
        return k == "op" and v in ops

    def take(self, op: str | None = None):
        kind, val = self.peek()
        if op is not None and val != op:
            raise QueryError(f"expected {op!r}, found {val or 'the end'!r}")
        self.i += 1
        return kind, val

    def expr(self):
        c = self.binary(0)
        if self.is_op("?"):
            self.take()
            a = self.expr()
            self.take(":")
            b = self.expr()
            return Op("?:", [c, a, b])
        return c

    def binary(self, level: int):
        if level == len(BINARY):
            return self.unary()
        left = self.binary(level + 1)
        while self.is_op(*BINARY[level]):
            _, op = self.take()
            left = Op(op, [left, self.binary(level + 1)])
        return left

    def unary(self):
        if self.is_op(*UNARY):
            _, op = self.take()
            return Op("u" + op if op not in ("!", "~") else op, [self.unary()])
        return self.atom()

    def atom(self):
        kind, val = self.peek()
        if kind == "num":
            self.take()
            return _number(val)
        if kind == "name":
            self.take()
            if self.is_op("("):
                return self.call(val)
            return Sig(val)
        if val == "(":
            self.take()
            e = self.expr()
            self.take(")")
            return e
        if val == "{":
            return self.concat()
        raise QueryError(f"expected a signal, a number or '(', found {val or 'the end'!r}")

    def call(self, fn: str):
        if fn not in FUNCTIONS:
            raise QueryError(f"{fn}: no such function (there are {', '.join(sorted(FUNCTIONS))})")
        self.take("(")
        args = [self.expr()]
        while self.is_op(","):
            self.take()
            args.append(self.expr())
        self.take(")")
        n = 1
        if fn == "$past" and len(args) == 2:
            if not isinstance(args[1], Num) or not args[1].value.known or args[1].value.v < 1:
                raise QueryError("$past(e, n): n is a number of cycles, 1 or more")
            n = args[1].value.v
            args = args[:1]
        if len(args) != 1:
            raise QueryError(f"{fn} takes one argument" + (" (and a count)" if fn == "$past"
                                                           else ""))
        return Call(fn, args, n)

    def concat(self):
        self.take("{")
        first = self.expr()
        if self.is_op("{"):  # replication {N{a, b}}
            if not isinstance(first, Num) or not first.value.known:
                raise QueryError("a replication count is a number")
            inner = self.concat()
            self.take("}")
            return Op("{}", inner.args * first.value.v)
        parts = [first]
        while self.is_op(","):
            self.take()
            parts.append(self.expr())
        self.take("}")
        return Op("{}", parts)


# ---- VHDL conditions ----------------------------------------------------------------------

VHDL_HINT = re.compile(
    r"/=|(?<![=!<>|])=(?![=>])|'[01uxzwlhUXZWLH-]'"
    r"|\b(and|or|not|xor|nand|nor|xnor|downto|mod|rem|rising_edge|falling_edge)\b"
    r'|\b[xXoObB]"[^"]*"|"[01_uxzUXZ-]+"', re.IGNORECASE)
VHDL_WORDS = {"and": "&&", "or": "||", "not": "!", "xor": "^", "mod": "%", "rem": "%",
              "xnor": "~^"}
VHDL_TOKEN = re.compile(r"""
      (?P<str>[xXoObB]?"[^"]*")
    | (?P<chr>'[01uxzwlhUXZWLH-]')
    | (?P<range>\(\s*(\d+)\s+(downto|to)\s+(\d+)\s*\))
    | (?P<name>[A-Za-z_][\w.]*)
    | (?P<ne>/=)
    | (?P<cmp><=|>=|==|!=|=>)
    | (?P<eq>=)
    | (?P<other>.)
""", re.VERBOSE | re.DOTALL)
CHR = {"0": "1'b0", "1": "1'b1", "l": "1'b0", "h": "1'b1", "z": "1'bz"}


def from_vhdl(text: str) -> str:
    """A VHDL condition as the Verilog this evaluator reads: = /= and or not, '1',
    "0101", x"1f", v(3 downto 0), v(2), rising_edge(clk). Verilog passes as it is."""
    if not VHDL_HINT.search(text):
        return text
    out, prev_name = [], False
    for m in VHDL_TOKEN.finditer(text):
        kind, tok = m.lastgroup, m.group()
        if kind == "other" and tok.isspace():
            out.append(tok)
            continue
        if kind == "str":
            base, digits = (tok[0].lower(), tok[2:-1]) if tok[0] != '"' else ("b", tok[1:-1])
            digits = digits.replace("_", "")
            bits = {"b": 1, "o": 3, "x": 4}[base] * len(digits)
            out.append(f"{bits}'{'h' if base == 'x' else base}{digits.lower()}")
        elif kind == "chr":
            out.append(CHR.get(tok[1].lower(), "1'bx"))
        elif kind == "range" and prev_name:
            while out and out[-1].isspace():
                out.pop()
            hi, d, lo = m.group(4), m.group(5), m.group(6)
            out.append(f"[{hi}:{lo}]" if d == "downto" else f"[{lo}:{hi}]")
        elif kind == "name":
            low = tok.lower()
            if low in VHDL_WORDS:
                out.append(f" {VHDL_WORDS[low]} ")
            elif low in ("rising_edge", "falling_edge"):
                out.append("$rose" if low == "rising_edge" else "$fell")
            elif low in ("nand", "nor"):
                raise QueryError(f"{tok}: write it as not (a and b)")
            else:
                out.append(tok)
        elif kind == "ne":
            out.append("!=")
        elif kind == "eq":
            out.append("==")
        else:
            out.append(tok)
        prev_name = kind == "name" and tok.lower() not in VHDL_WORDS
    text = "".join(out)
    # an index in parentheses after a name: v(3) -> v[3]
    return re.sub(r"(?<=[\w\]])\(\s*(\d+)\s*\)", r"[\1]", text)


def parse(text: str):
    p = _Parser(tokenize(from_vhdl(text)))
    e = p.expr()
    if p.i != len(p.t):
        raise QueryError(f"unexpected {p.t[p.i][1]!r} in the condition")
    return e


def _children(e) -> list:
    return e.args if isinstance(e, (Op, Call)) else []


def signals(e) -> list[Sig]:
    if isinstance(e, Sig):
        return [e]
    return [s for a in _children(e) for s in signals(a)]


def depth(e, back: int = 0) -> int:
    """How many cycles back the expression looks ($past, $rose, ...)."""
    if isinstance(e, Call) and e.fn in TEMPORAL:
        back += e.n
    return max([back] + [depth(a, back) for a in _children(e)])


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


# ---- types: width and signedness, self-determined ------------------------------------------

def width(e) -> int:
    if isinstance(e, Num):
        return e.value.w if e.fill is None else 1
    if isinstance(e, Sig):
        if e.var is None:
            return 32 if e.const is None else max(e.const.bit_length(), 1)
        return e.var.bits or 1
    if isinstance(e, Call):
        if e.fn in ("$past", "$signed", "$unsigned"):
            return width(e.args[0])
        return 32 if e.fn == "$countones" else 1
    op = e.op
    if op in ("!", "&&", "||", "==", "!=", "===", "!==", "<", "<=", ">", ">=") \
            or op in ("u&", "u|", "u^", "u~&", "u~|", "u~^", "u^~"):
        return 1
    if op in ("~", "u-", "u+", "<<", ">>", "<<<", ">>>"):
        return width(e.args[0])
    if op == "?:":
        return max(width(e.args[1]), width(e.args[2]))
    if op == "{}":
        return sum(width(a) for a in e.args)
    return max(width(a) for a in e.args)


def signed(e) -> bool:
    if isinstance(e, Num):
        return e.value.s
    if isinstance(e, Sig):
        # declared signed (from a design index); a part-select is unsigned, as in SV
        return e.var is not None and e.var.signed and e.var.hi is None
    if isinstance(e, Call):
        if e.fn == "$signed":
            return True
        return e.fn == "$past" and signed(e.args[0])
    op = e.op
    if op in ("~", "u-", "u+", "<<", ">>", "<<<", ">>>"):
        return signed(e.args[0])
    if op == "?:":
        return signed(e.args[1]) and signed(e.args[2])
    if op in ("+", "-", "*", "/", "%", "&", "|", "^", "~^", "^~"):
        return signed(e.args[0]) and signed(e.args[1])
    return False


# ---- evaluation -----------------------------------------------------------------------------

@dataclass
class Env:
    """Values for evaluation: get(name, back) is a signal's value `back` cycles ago."""
    now: dict[str, Value | None] = field(default_factory=dict)
    past: object = None  # callable (name, back) -> Value | None

    def get(self, name: str, back: int) -> Value | None:
        if back == 0:
            return self.now.get(name)
        if self.past is None:
            return None
        return self.past(name, back)


def ev(e, w: int, sg: bool, env: Env, back: int = 0) -> V:
    """The value of e in a context of width w and signedness sg."""
    if isinstance(e, Num):
        if e.fill is not None:
            c = e.fill
            m = (1 << w) - 1
            return V(m if c == "1" else 0, m if c in "xz" else 0, w, False, m if c == "z" else 0)
        return ext(e.value, w, sg)
    if isinstance(e, Sig):
        if e.var is None:
            return ext(V(e.const, 0, max(e.const.bit_length(), 1)), w, False)
        return ext(from_value(env.get(e.var.shown, back), e.var.bits), w, sg)
    if isinstance(e, Call):
        return _call(e, w, sg, env, back)
    op, a = e.op, e.args
    if op in ("!", "&&", "||"):
        vals = [_self(x, env, back).truth() for x in a]
        if op == "!":
            r = None if vals[0] is None else 1 - vals[0]
        elif op == "&&":
            r = 0 if 0 in vals else (None if None in vals else 1)
        else:
            r = 1 if 1 in vals else (None if None in vals else 0)
        return _bit(r, w)
    if op.startswith("u") and op not in ("u-", "u+"):
        return _bit(_reduce(op[1:], _self(a[0], env, back)), w)
    if op in ("==", "!=", "===", "!==", "<", "<=", ">", ">="):
        cw = max(width(a[0]), width(a[1]))
        cs = signed(a[0]) and signed(a[1])
        x, y = ev(a[0], cw, cs, env, back), ev(a[1], cw, cs, env, back)
        return _bit(_compare(op, x, y), w)
    if op == "{}":
        v = u = z = n = 0
        for part in a:
            p = _self(part, env, back)
            v, u, z, n = v << p.w | p.v, u << p.w | p.u, z << p.w | p.z, n + p.w
        return ext(V(v, u, n, False, z), w, False)
    if op == "?:":
        c = _self(a[0], env, back).truth()
        cw = max(w, width(e))
        x, y = ev(a[1], cw, sg, env, back), ev(a[2], cw, sg, env, back)
        if c == 1:
            return x
        if c == 0:
            return y
        diff = (x.v ^ y.v) | x.u | y.u
        return V(x.v & ~diff & x.mask, diff & x.mask, cw, sg)
    cw = max(w, width(e))
    if op in ("<<", ">>", "<<<", ">>>"):
        x = ev(a[0], cw, sg, env, back)
        n = _self(a[1], env, back)
        if not n.known:
            return X(cw)
        k = n.v
        m = x.mask
        if op in ("<<", "<<<"):
            return V(x.v << k & m, x.u << k & m, cw, sg, x.z << k & m)
        if op == ">>>" and sg and x.w:
            return ext(V(x.v >> k, x.u >> k, max(cw - k, 1), True, x.z >> k), cw, True) \
                if k < cw else ext(V(x.v >> (cw - 1), x.u >> (cw - 1), 1, True), cw, True)
        return V(x.v >> k, x.u >> k, cw, sg, x.z >> k)
    if op in ("~", "u-", "u+"):
        x = ev(a[0], cw, sg, env, back)
        if op == "~":
            return V(~x.v & ~x.u & x.mask, x.u, cw, sg)
        if op == "u+":
            return x
        return X(cw) if x.u else V(-x.v & x.mask, 0, cw, sg)
    x, y = ev(a[0], cw, sg, env, back), ev(a[1], cw, sg, env, back)
    m = (1 << cw) - 1
    if op in ("&", "|", "^", "~^", "^~"):
        return _bitwise(op, x, y, cw, sg)
    if x.u or y.u:
        return X(cw)
    xi, yi = (x.int(), y.int()) if sg else (x.v, y.v)
    if op == "+":
        r = xi + yi
    elif op == "-":
        r = xi - yi
    elif op == "*":
        r = xi * yi
    else:
        if yi == 0:
            return X(cw)
        q = abs(xi) // abs(yi) * (1 if (xi < 0) == (yi < 0) else -1)
        r = q if op == "/" else xi - q * yi
    return V(r & m, 0, cw, sg)


def _self(e, env: Env, back: int) -> V:
    return ev(e, width(e), signed(e), env, back)


def _bit(r: int | None, w: int) -> V:
    return ext(V(0, 1, 1) if r is None else V(r, 0, 1), w, False)


def _bitwise(op: str, x: V, y: V, w: int, sg: bool) -> V:
    m = (1 << w) - 1
    x0, x1 = ~x.v & ~x.u & m, x.v  # known 0 bits, known 1 bits
    y0, y1 = ~y.v & ~y.u & m, y.v
    if op == "&":
        one, zero = x1 & y1, x0 | y0
    elif op == "|":
        one, zero = x1 | y1, x0 & y0
    else:
        known = ~(x.u | y.u) & m
        r = (x.v ^ y.v) & known
        if op != "^":
            r = ~r & known
        return V(r, ~known & m, w, sg)
    return V(one, m & ~(one | zero), w, sg)


def _reduce(op: str, x: V) -> int | None:
    inv = op.startswith("~")
    base = op.lstrip("~").rstrip("~") or "^"
    if base == "&":
        r = 0 if (~x.v & ~x.u & x.mask) else (None if x.u else 1)
    elif base == "|":
        r = 1 if x.v else (None if x.u else 0)
    else:
        r = None if x.u else bin(x.v).count("1") & 1
    if r is None or not inv:
        return r
    return 1 - r


def _compare(op: str, x: V, y: V) -> int | None:
    if op in ("===", "!=="):
        same = x.v == y.v and x.u == y.u and x.z == y.z
        return int(same) if op == "===" else int(not same)
    if op in ("==", "!="):
        known = ~(x.u | y.u) & x.mask
        if (x.v ^ y.v) & known:
            return 0 if op == "==" else 1
        if x.u or y.u:
            return None
        return int(x.v == y.v) if op == "==" else int(x.v != y.v)
    if x.u or y.u:
        return None
    xi, yi = (x.int(), y.int()) if x.s and y.s else (x.v, y.v)
    return int({"<": xi < yi, "<=": xi <= yi, ">": xi > yi, ">=": xi >= yi}[op])


def _call(e: Call, w: int, sg: bool, env: Env, back: int) -> V:
    fn, arg = e.fn, e.args[0]
    if fn == "$past":
        return ev(arg, w, sg, env, back + e.n)
    if fn in ("$signed", "$unsigned"):
        x = _self(arg, env, back)
        return ext(V(x.v, x.u, x.w, fn == "$signed", x.z), w, sg and fn == "$signed")
    if fn in ("$rose", "$fell"):
        now, before = _self(arg, env, back), _self(arg, env, back + 1)
        want = 1 if fn == "$rose" else 0
        nb = None if now.u & 1 else now.v & 1
        bb = None if before.u & 1 else before.v & 1
        if nb is None:
            return _bit(None, w)
        return _bit(int(nb == want and bb != want), w)
    if fn in ("$stable", "$changed"):
        now, before = _self(arg, env, back), _self(arg, env, back + 1)
        same = now.v == before.v and now.u == before.u
        return _bit(int(same) if fn == "$stable" else int(not same), w)
    x = _self(arg, env, back)
    if fn == "$isunknown":
        return _bit(int(bool(x.u)), w)
    if x.u:
        return X(w) if fn == "$countones" else _bit(None, w)
    ones = bin(x.v).count("1")
    if fn == "$countones":
        return ext(V(ones, 0, 32), w, False)
    return _bit(int(ones == 1) if fn == "$onehot" else int(ones <= 1), w)


def value(e, env: Env | dict) -> V:
    if isinstance(env, dict):
        env = Env(env)
    return _self(e, env, 0)


def evaluate(e, env: Env | dict) -> int | None:
    """The value of the expression as a number, None when any bit of it is unknown."""
    r = value(e, env)
    if r.u:
        return None
    return r.int() if r.s else r.v


def truth(e, env: Env | dict) -> int | None:
    """Whether the condition holds: 1 with a known 1 bit, 0 with every bit 0, else None."""
    return value(e, env).truth()
