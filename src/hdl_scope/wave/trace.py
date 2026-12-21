"""Queries over an indexed trace: names, times and cycles, values."""

from __future__ import annotations

import bisect
import fnmatch
import re
import sqlite3
from dataclasses import dataclass
from fractions import Fraction

from . import db
from .values import Value, decode, fmt, is_known, select

UNITS = {"s": 0, "ms": -3, "us": -6, "ns": -9, "ps": -12, "fs": -15, "as": -18, "zs": -21}
AT = re.compile(r"^@?\s*(-?\d+(?:\.\d+)?)\s*([a-z]*)$", re.IGNORECASE)
DOMAIN_AT = re.compile(r"^@?([A-Za-z_$][\w$.]*(?::(?:pos|neg))?):(-?\d+)$")
RESET_AT = re.compile(r"^@?reset\s*(?:([+-])\s*(\d+))?$", re.IGNORECASE)
SELECT = re.compile(r"^(.*?)\[(\d+)(?::(\d+))?\]$")


def internal(path: str) -> bool:
    """A simulator's own variable, not the design's: Icarus's $ivl_for_loop0.i, _ivl_2."""
    return any(part.startswith(("$", "_ivl_")) for part in path.split("."))


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class QueryError(db.Error):
    """A question the index cannot answer: an unknown or ambiguous name, a bad place."""


@dataclass(frozen=True)
class Var:
    path: str
    width: int | None
    kind: str
    sid: int
    hi: int | None = None  # a bit select of the variable, when the name asked for one
    lo: int | None = None
    net: int | None = None  # the net it is one of (var.net); None: its own
    signed: bool = False  # declared signed (known from a design index or the trace)

    @property
    def ident(self) -> int:
        """What makes two names one signal: the net, or the signal id."""
        return self.net if self.net is not None else self.sid

    @property
    def shown(self) -> str:
        if self.hi is None:
            return self.path
        return f"{self.path}[{self.hi}]" if self.hi == self.lo else \
            f"{self.path}[{self.hi}:{self.lo}]"

    @property
    def bits(self) -> int | None:
        return self.width if self.hi is None else self.hi - self.lo + 1

    def apply(self, v: Value | None) -> Value | None:
        if v is None or self.hi is None:
            return v
        return select(v, self.width, self.hi, self.lo)


@dataclass(frozen=True)
class Point:
    """A place in the run: a cycle of the indexed clock, or a time in ticks."""
    cycle: int | None = None
    tick: int | None = None
    strict: bool = False  # the value just before tick (a cycle of another clock), not at it
    label: str | None = None


class Trace:
    def __init__(self, con: sqlite3.Connection, domain: str | None = None):
        self.con = con
        self.meta = dict(con.execute("SELECT key, value FROM meta"))
        self.clocks = con.execute("SELECT id, path, edge FROM clock ORDER BY id").fetchall()
        self.end = int(self.meta["end"])
        self.clock = None
        self.edge = "pos"
        self.edges: list[int] = []
        if domain is not None:
            cid = self.clock_id(domain)
        elif self.meta.get("clock"):
            cid = 0
        else:
            cid = None
        if cid is not None:
            _, self.clock, self.edge = self.clocks[cid]
            self.edges = self.clock_edges(cid)
        self.factor = int(self.meta["factor"])
        self.unit = self.meta["unit"]
        self.enums: dict[int, dict[int, str]] = {}
        for sid, val, label in con.execute("SELECT sid, value, label FROM enum"):
            self.enums.setdefault(sid, {})[val] = label

    @classmethod
    def open(cls, path: str | None = None, domain: str | None = None) -> Trace:
        try:
            return cls(db.open_ro(path), domain)
        except db.IndexError_ as e:
            raise QueryError(str(e)) from e

    # ---- clocks ------------------------------------------------------------------------

    def clock_id(self, spec: str) -> int:
        """A clock named as SIG, SIG:pos or SIG:neg (a full path or a unique tail)."""
        name, _, edge = spec.partition(":")
        if edge not in ("", "pos", "neg"):
            raise QueryError(f"{spec}: a clock is SIG, SIG:pos or SIG:neg")
        hit = [c for c in self.clocks
               if (c[1] == name or c[1].endswith("." + name)) and c[2] == (edge or "pos")]
        paths = {c[1] for c in hit}
        if not hit:
            names = " ".join(sorted({c[1] for c in self.clocks})) or "none"
            raise QueryError(f"{spec}: not a clock of the index (clocks: {names}; "
                             "`wave-scope rebuild --clock SIG` adds one)")
        if len(paths) > 1:
            raise QueryError(f"{spec} is ambiguous: {' '.join(sorted(paths))}")
        if not edge and len(hit) > 1:
            hit = [c for c in hit if c[0] == 0] or hit
        return hit[0][0]

    def clock_edges(self, cid: int) -> list[int]:
        return [t for (t,) in self.con.execute(
            "SELECT t FROM edge WHERE clk=? ORDER BY n", (cid,))]

    # ---- names -------------------------------------------------------------------------

    def _vars(self, where: str, args: tuple) -> list[Var]:
        return [Var(p, w, k, s, None, None, n, bool(sg)) for p, w, k, s, n, sg in
                self.con.execute(f"SELECT path, width, kind, sid, net, signed FROM var "
                                 f"WHERE {where} ORDER BY path", args)]

    def find(self, name: str) -> list[Var]:
        """Every variable a name can mean: a full path, a unique tail of one, a wildcard."""
        name = name.strip()
        hit = self._vars("path=?", (name,))
        if hit:
            return hit
        if not any(c in name for c in "*?"):  # a tail, brackets taken literally (gen[2].x)
            hit = [v for v in self._vars("name=?", (name.rsplit(".", 1)[-1],))
                   if v.path == name or v.path.endswith("." + name)]
            if not hit:
                hit = [v for v in self._vars("path LIKE ? ESCAPE '\\'",
                                             ("%." + _like(name),))]
            if hit:
                return hit
        m = SELECT.match(name)
        if m and not any(c in m.group(1) for c in "*?"):
            base = self.find(m.group(1))
            hi = int(m.group(2))
            lo = int(m.group(3)) if m.group(3) is not None else hi
            if hi < lo:
                raise QueryError(f"{name}: write a select most significant bit first")
            out = []
            for v in base:
                if v.width is None or hi >= v.width:
                    raise QueryError(f"{name}: {v.path} has {v.width or 'no'} bits")
                out.append(Var(v.path, v.width, v.kind, v.sid, hi, lo, v.net))
            return out
        if any(c in name for c in "*?"):
            pat = name if "." in name.lstrip("*") or name.startswith("*") else "*." + name
            like = _like(pat).replace("*", "%").replace("?", "_")
            cands = self._vars("path LIKE ? ESCAPE '\\'", (like,))
            lit = pat.replace("[", "[[]")  # brackets are indexes here, not sets
            return [v for v in cands if fnmatch.fnmatchcase(v.path, lit)
                    or fnmatch.fnmatchcase(v.path, name.replace("[", "[[]"))]
        return []

    def one(self, name: str) -> Var:
        hit = self.find(name)
        if not hit:
            raise QueryError(f"{name}: no such signal in the trace "
                             "(`wave-scope signals PATTERN` lists names)")
        # Names of one signal (a port and its net) are one answer: the shortest path.
        if len({v.ident for v in hit}) == 1 and len({(v.hi, v.lo) for v in hit}) == 1:
            return min(hit, key=lambda v: (len(v.path), v.path))
        listed = "\n  ".join(v.shown for v in hit[:12])
        more = f"\n  ... {len(hit) - 12} more" if len(hit) > 12 else ""
        raise QueryError(f"{name} is ambiguous; it names:\n  {listed}{more}")

    def aliases(self, v: Var) -> list[str]:
        return [p for (p,) in self.con.execute(
            "SELECT path FROM var WHERE sid=? AND path<>? ORDER BY length(path), path",
            (v.sid, v.path))]

    # ---- enums -------------------------------------------------------------------------

    def label(self, v: Var, val: Value | None) -> str | None:
        """The enum label of a value, when the variable has an enum type in the trace."""
        if v.hi is not None or val is None or not is_known(val):
            return None
        return self.enums.get(v.sid, {}).get(val)

    def fmt(self, v: Var, val: Value | None, radix: str = "hex", both: bool = True) -> str:
        """A value as printed: an enum's label (with the number, if both), else the number.
        A signed variable in decimal prints negative when its sign bit is set."""
        lab = self.label(v, val)
        if radix == "dec" and v.signed and v.hi is None and isinstance(val, int) \
                and v.bits and val >> (v.bits - 1):
            val = val - (1 << v.bits)
        num = fmt(val, v.bits, radix)
        if lab is None:
            return num
        return f"{lab} ({num})" if both else lab

    def enum_value(self, label: str, prefer: list[int] = ()) -> int | None:
        """The value of an enum label: in the enums of the signals preferred, else in any."""
        for sids, fold in ((list(prefer), False), (list(self.enums), False),
                           (list(prefer), True), (list(self.enums), True)):
            # exact first; then without case, as VHDL's labels are (GHW stores them lower)
            vals = {val for sid in sids for val, lab in self.enums.get(sid, {}).items()
                    if lab == label or (fold and lab.lower() == label.lower())}
            if len(vals) == 1:
                return vals.pop()
            if len(vals) > 1:
                raise QueryError(f"{label}: an enum label with several values "
                                 f"({', '.join(map(str, sorted(vals)))}); compare with a number")
        return None

    # ---- time --------------------------------------------------------------------------

    @property
    def reset(self) -> str | None:
        return self.meta.get("reset") or None

    def reset_point(self) -> Point:
        """The first place out of reset: a cycle, or a time without a clock."""
        if not self.reset:
            raise QueryError("@reset: no reset found in the trace "
                             "(`wave-scope rebuild --reset SIG` names one)")
        t = int(self.meta["reset_end"])
        if not self.clock:
            return Point(tick=t)
        n = bisect.bisect_right(self.edges, t) - 1  # the first cycle that samples it released
        return Point(cycle=min(max(n, 0), len(self.edges) - 1))

    def parse_at(self, text: str) -> Point:
        d = DOMAIN_AT.match(text.strip())
        if d and not RESET_AT.match(text.strip()):
            spec, n = d.group(1), int(d.group(2))
            cid = self.clock_id(spec)
            if self.clock and self.clocks[cid][1:] == (self.clock, self.edge):
                return self.parse_at(f"@{n}")
            edges = self.clock_edges(cid)
            if n < 0:
                n += len(edges)
            if not 0 <= n < len(edges):
                raise QueryError(f"{text}: {spec} has cycles 0..{len(edges) - 1}")
            label = f"@{spec}:{n}"
            if n + 1 < len(edges):
                return Point(tick=edges[n + 1], strict=True, label=label)
            return Point(tick=self.end, label=label)
        r = RESET_AT.match(text.strip())
        if r:
            p = self.reset_point()
            k = int(r.group(2) or 0) * (-1 if r.group(1) == "-" else 1)
            if p.cycle is None:
                if k:
                    raise QueryError(f"{text}: without a clock, @reset takes no cycle count")
                return p
            if p.cycle + k < 0:
                raise QueryError(f"{text}: before cycle 0")
            return self.parse_at(f"@{p.cycle + k}")
        m = AT.match(text.strip())
        if not m:
            raise QueryError(f"{text}: a place is @CYCLE (of {self.clock or 'no clock'}) "
                             "or @TIME with a unit, e.g. @1042 or @10420ns")
        num, unit = m.group(1), m.group(2).lower()
        if unit and unit not in UNITS and unit not in ("t", "tick", "ticks"):
            raise QueryError(f"{text}: unknown unit {unit!r} (s ms us ns ps fs, or t for "
                             "the trace's own ticks)")
        if not unit:
            if "." in num:
                raise QueryError(f"{text}: a cycle is a whole number")
            if self.clock:
                n = int(num)
                if n < 0:
                    n += len(self.edges)
                if not 0 <= n < len(self.edges):
                    raise QueryError(f"{text}: the run has cycles 0..{len(self.edges) - 1} "
                                     f"of {self.clock}")
                return Point(cycle=n)
            return Point(tick=int(num))
        t = self.ticks(Fraction(num), unit, text)
        if t > self.end:
            # A dump ends at its last change, and a testbench that stops at a failing check
            # often stops before the edge it checked at is dumped: nothing changed since,
            # so within a clock period of the end every signal has its last value.
            period = self.edges[-1] - self.edges[-2] if len(self.edges) > 1 else 0
            if t > self.end + period:
                raise QueryError(f"{text}: after the end of the trace "
                                 f"({self.fmt_tick(self.end)})")
            t = self.end
        if t < 0:
            raise QueryError(f"{text}: before the start of the trace")
        return Point(tick=t)

    def ticks(self, value: Fraction, unit: str, text: str = "") -> int:
        if unit.lower() in ("t", "tick", "ticks"):  # the trace's own ticks, any timescale
            if value.denominator != 1:
                raise QueryError(f"{text}: ticks are whole numbers")
            return int(value)
        mine = UNITS.get(self.unit)
        if mine is None:
            raise QueryError(f"{text}: the trace has no $timescale, so no time unit; give "
                             f"its ticks: @{value}t")
        if unit not in UNITS:
            raise QueryError(f"{text}: {unit!r} is not a time unit "
                             f"({', '.join(UNITS)}, or t for the trace's ticks)")
        t = value * Fraction(10) ** (UNITS[unit] - mine) / self.factor
        if t.denominator != 1:
            raise QueryError(f"{text}: not a whole number of the trace's ticks "
                             f"({self.factor}{self.unit})")
        return int(t)

    def fmt_tick(self, t: int) -> str:
        mine = UNITS.get(self.unit)
        if mine is None:
            return f"{t}t"  # ticks: no $timescale
        val = Fraction(t * self.factor)
        exp = mine
        while val and val % 1000 == 0 and exp + 3 <= 0:
            val /= 1000
            exp += 3
        name = {v: k for k, v in UNITS.items()}[exp]
        return f"{val}{name}"

    def edge_at(self, t: int) -> int | None:
        """The number of the rising edge at exactly time t, if there is one."""
        i = bisect.bisect_left(self.edges, t)
        return i if i < len(self.edges) and self.edges[i] == t else None

    def cycle_of(self, t: int) -> int | None:
        """The cycle a change at time t is first seen in (None before the first edge)."""
        if not self.edges:
            return None
        n = bisect.bisect_right(self.edges, t) - 1
        return n if n >= 0 else None

    def fmt_at(self, t: int) -> str:
        """A change time, as the cycle that sees it when there is a clock."""
        if self.clock:
            n = self.cycle_of(t)
            return f"@{n}" if n is not None else "before @0"
        return f"@{self.fmt_tick(t)}"

    def fmt_point(self, p: Point) -> str:
        if p.label:
            return p.label
        return f"@{p.cycle}" if p.cycle is not None else f"@{self.fmt_tick(p.tick)}"

    def sample_tick(self, p: Point) -> tuple[int, bool]:
        """(t, strict): the value at a point is the last change before t (strict) or at it.

        A cycle's value is what the clock's next rising edge samples: the last change
        before that edge. The last cycle has no next edge; its value is the end value.
        """
        if p.cycle is None:
            return p.tick, p.strict
        if p.cycle + 1 < len(self.edges):
            return self.edges[p.cycle + 1], True
        return self.end, False

    # ---- values ------------------------------------------------------------------------

    def raw_at(self, sid: int, t: int, strict: bool) -> tuple[int, Value] | None:
        op = "<" if strict else "<="
        row = self.con.execute(
            f"SELECT t, v FROM chg WHERE sid=? AND t {op} ? ORDER BY t DESC LIMIT 1",
            (sid, t)).fetchone()
        return (row[0], decode(row[1])) if row else None

    def at(self, v: Var, p: Point) -> Value | None:
        t, strict = self.sample_tick(p)
        r = self.raw_at(v.sid, t, strict)
        return v.apply(r[1]) if r else None

    def history(self, v: Var, t0: int | None = None, t1: int | None = None):
        """(t, value) for every change of the variable (or of its selected bits) in [t0, t1]."""
        q = "SELECT t, v FROM chg WHERE sid=?"
        args: list = [v.sid]
        if t0 is not None:
            q += " AND t>=?"
            args.append(t0)
        if t1 is not None:
            q += " AND t<=?"
            args.append(t1)
        prev = object()
        if t0 is not None and v.hi is not None:
            before = self.raw_at(v.sid, t0, True)
            prev = v.apply(before[1]) if before else object()
        for t, s in self.con.execute(q + " ORDER BY t", args):
            val = v.apply(decode(s))
            if val != prev:
                yield t, val
                prev = val

    def since(self, v: Var, p: Point) -> tuple[int | None, Value | None]:
        """When the value at p was set (a change time), and the value before it."""
        t, strict = self.sample_tick(p)
        set_at = None
        before = None
        cur = self.at(v, p)
        rows = self.con.execute(
            f"SELECT t, v FROM chg WHERE sid=? AND t {'<' if strict else '<='} ? "
            "ORDER BY t DESC", (v.sid, t))
        for ct, s in rows:
            val = v.apply(decode(s))
            if val == cur:
                set_at = ct
                continue
            before = val
            break
        return set_at, before

    def range_ticks(self, text: str | None) -> tuple[int | None, int | None]:
        """@A..B (cycles or times) as a closed tick range; None for an open end."""
        if not text:
            return None, None
        a, sep, b = text.lstrip("@").partition("..")
        if not sep:
            raise QueryError(f"{text}: a range is @A..B, either end may be left out")

        def tick(part: str, is_end: bool) -> int | None:
            if not part.strip():
                return None
            try:
                p = self.parse_at(part)
            except QueryError:
                if not is_end:
                    raise
                return None  # a range's end past the run: to the end
            if p.cycle is None:
                return p.tick
            if not is_end:
                return self.edges[p.cycle]
            return self.edges[p.cycle + 1] - 1 if p.cycle + 1 < len(self.edges) else None
        return tick(a, False), tick(b, True)
