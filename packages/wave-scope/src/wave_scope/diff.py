"""Two runs against each other: the first cycle where they differ, and what differs then."""

from __future__ import annotations

import os

from . import db
from .build import build
from .query import Result, _json
from .trace import QueryError, Trace, Var
from .values import Value


def open_other(tr: Trace, other: str, index_path: str) -> Trace:
    """The other run: an index, or a trace indexed beside this one (reused while fresh)."""
    if other.endswith(".db"):
        return Trace.open(other)
    if not os.path.exists(other):
        raise QueryError(f"no trace or index at {other}")
    out = os.path.join(os.path.dirname(index_path), "diff",
                       os.path.basename(other).replace(".", "_") + ".db")
    fresh = False
    if os.path.exists(out):
        try:
            _, meta = db.read_meta(out)
            st = os.stat(other)
            fresh = (meta.get("schema") == db.SCHEMA_VERSION
                     and meta.get("trace") == os.path.abspath(other)
                     and meta.get("trace_mtime") == repr(st.st_mtime)
                     and meta.get("trace_size") == str(st.st_size))
        except (db.IndexError_, OSError):
            fresh = False
    if not fresh:
        clock = tr.clock.rpartition(".")[2] if tr.clock else None
        try:
            build(other, out, clock, tr.meta.get("reset_arg") or None,
                  tr.meta.get("edge") or "pos")
        except Exception:  # its clock has another name: let it find one
            build(other, out)
    return Trace.open(out)


def _cycles(tr: Trace, v: Var) -> list[tuple[int, Value]]:
    """(cycle, value) where the value at the cycle changes: the run of values per cycle."""
    out: list[tuple[int, Value]] = []
    for t, val in tr.history(v):
        n = tr.cycle_of(t)
        n = 0 if n is None else n
        if out and out[-1][0] == n:
            out[-1] = (n, val)
            if len(out) > 1 and out[-2][1] == val:
                out.pop()
        elif not out or out[-1][1] != val:
            out.append((n, val))
    return out


def _first_diff(a: list, b: list, last: int) -> tuple[int, Value, Value] | None:
    """The first cycle up to last where two runs of values differ."""
    i = j = 0
    va = vb = None
    cyc = 0
    while cyc <= last:
        while i < len(a) and a[i][0] <= cyc:
            va = a[i][1]
            i += 1
        while j < len(b) and b[j][0] <= cyc:
            vb = b[j][1]
            j += 1
        if va != vb:
            return cyc, va, vb
        nxt = min(a[i][0] if i < len(a) else last + 1, b[j][0] if j < len(b) else last + 1)
        cyc = nxt
    return None


def _key(path: str, strip: bool) -> str:
    return path.split(".", 1)[1] if strip and "." in path else path


def _stimulus(tr: Trace, v: Var) -> bool:
    """Whether a signal is driven from outside the design: an input of the top level, or a
    variable the testbench's root scope assigns (a reg there, when the trace has no
    directions)."""
    row = tr.con.execute("SELECT kind, direction, scope FROM var WHERE path=?",
                         (v.path,)).fetchone()
    kind, direction, scope = row
    if direction == "input":
        top = tr.con.execute("SELECT min(length(scope) - length(replace(scope, '.', ''))) "
                             "FROM var WHERE direction='input'").fetchone()[0]
        return scope.count(".") == top
    return "." not in scope and kind in ("reg", "logic")


def diff(tr: Trace, other: Trace, patterns: list[str], first_only: bool, radix: str,
         limit: int, names: tuple[str, str]) -> Result:
    if not tr.clock or not other.clock:
        raise QueryError("diff compares cycles: both runs need a clock")
    roots_a = {p.split(".")[0] for p, in tr.con.execute("SELECT path FROM var")}
    roots_b = {p.split(".")[0] for p, in other.con.execute("SELECT path FROM var")}
    strip = roots_a != roots_b
    if patterns:
        vs = [v for p in patterns for v in tr.find(p if any(c in p for c in "*?")
                                                   else f"*{p}*")]
    else:
        vs = tr._vars("width IS NOT NULL OR 1", ())
    by_sid: dict[int, Var] = {}
    for v in sorted(vs, key=lambda v: (len(v.path), v.path)):
        by_sid.setdefault(v.sid, v)
    theirs = {_key(v.path, strip): v for v in other._vars("1", ())}
    last = min(len(tr.edges), len(other.edges)) - 1
    found = []
    unmatched = 0
    clocks = {tr.clock, *(c[1] for c in tr.clocks)}
    for v in by_sid.values():
        if v.path in clocks:
            continue
        w = theirs.get(_key(v.path, strip))
        if w is None:
            unmatched += 1
            continue
        d = _first_diff(_cycles(tr, v), _cycles(other, w), last)
        if d:
            found.append((d[0], v, d[1], d[2]))
    found.sort(key=lambda f: (f[0], f[1].path))
    r = Result()
    a, b = names
    if not found:
        r.lines.append(f"no difference in {last + 1} cycles over {len(by_sid) - unmatched} "
                       f"signals" + (f" ({unmatched} only in {a})" if unmatched else ""))
        return r
    first = found[0][0]
    at_first = [f for f in found if f[0] == first]
    r.lines.append(f"first difference @{first}: {len(at_first)} signal"
                   f"{'s' if len(at_first) != 1 else ''}")
    stim = [f for f in at_first if _stimulus(tr, f[1])]
    rows = at_first if first_only else found
    for cyc, v, va, vb in rows[:limit or None]:
        mark = "  (stimulus)" if _stimulus(tr, v) else ""
        r.lines.append(f"  @{cyc:<5} {v.path}  {tr.fmt(v, va, radix)} ({a}) / "
                       f"{tr.fmt(v, vb, radix)} ({b}){mark}")
        r.records.append({"cycle": cyc, "signal": v.path, a: _json(va), b: _json(vb),
                          "stimulus": bool(mark)})
    if limit and len(rows) > limit:
        r.lines.append(f"  ... {len(rows) - limit} more (--limit 0 shows all)")
    if stim:
        r.lines.append("an input of the design differs first: a stimulus difference, not a "
                       "design one (" + " ".join(f[1].path for f in stim) + ")")
    else:
        deepest = max(at_first, key=lambda f: (f[1].path.count("."),
                                               f[1].kind in ("reg", "logic"), f[1].path))[1]
        r.lines.append("no input differs at that cycle: the difference starts in the design "
                       f"(look at {deepest.path} @{first} and its inputs @{first - 1} in "
                       "each run)")
    if len(tr.edges) != len(other.edges):
        r.lines.append(f"the runs have {len(tr.edges)} and {len(other.edges)} cycles; "
                       f"compared @0..{last}")
    return r
