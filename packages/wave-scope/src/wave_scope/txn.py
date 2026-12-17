"""Transactions on valid/ready interfaces, found by name, from cycle values."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .query import Result, _json, _samples
from .trace import Point, QueryError, Trace, Var, internal

VALID = re.compile(r"^(?P<p>.*?)(?P<sep>_?)(?P<t>t?)valid(?P<suf>_[io]|_in|_out)?$", re.I)


@dataclass
class Iface:
    scope: str
    prefix: str  # the name before valid: in_, m_axis_t, ...
    valid: Var
    ready: Var | None
    data: list[Var] = field(default_factory=list)
    last: Var | None = None

    @property
    def name(self) -> str:
        p = self.prefix.rstrip("_") or "(no prefix)"
        return f"{self.scope}.{p}"


def find(tr: Trace) -> list[Iface]:
    out = []
    rows = [v for v in tr._vars("width IS NOT NULL", ()) if not internal(v.path)]
    by_scope: dict[str, list[Var]] = {}
    for v in rows:
        by_scope.setdefault(v.path.rpartition(".")[0], []).append(v)
    for scope, vs in sorted(by_scope.items()):
        names = {v.path.rpartition(".")[2]: v for v in vs}
        for n, v in sorted(names.items()):
            m = VALID.match(n)
            if not m or v.width != 1:
                continue
            p, sep, t, suf = m.group("p"), m.group("sep"), m.group("t"), m.group("suf") or ""
            stem = p + sep + t  # what precedes valid, the t of tvalid included
            ready = names.get(f"{stem}ready{suf}") or names.get(f"{stem}rdy{suf}")
            last = names.get(f"{stem}last{suf}")
            skip = {n, ready and ready.path.rpartition(".")[2]}
            data = [x for k, x in sorted(names.items()) if p and k.startswith(p + sep)
                    and k not in skip and x.width and not VALID.match(k)
                    and not k.endswith(("ready", "rdy"))]
            out.append(Iface(scope, p + sep, v, ready, data, last))
    return out


def pick(tr: Trace, name: str) -> Iface:
    ifs = find(tr)
    name = name.rstrip("_")
    hit = [i for i in ifs if i.name == name or i.name.endswith("." + name)]
    if not hit:
        known = "\n  ".join(i.name for i in ifs[:20]) or "(none)"
        raise QueryError(f"{name}: no valid/ready interface by that name; found:\n  {known}")
    # The same interface seen at several levels (a port and the net above it): the deepest
    # scope, where the data names are complete.
    if len({frozenset((i.valid.sid, i.ready.sid if i.ready else -1)) for i in hit}) == 1:
        return max(hit, key=lambda i: (len(i.data), i.scope.count(".")))
    raise QueryError(f"{name} is ambiguous; it names:\n  " +
                     "\n  ".join(i.name for i in hit[:12]))


@dataclass
class Xfer:
    cycle: int
    wait: int
    data: dict


def transfers(tr: Trace, i: Iface, c0: int, c1: int) -> tuple[list[Xfer], dict]:
    points = [tr.sample_tick(Point(cycle=n)) for n in range(c0, c1 + 1)]
    valid = _samples(tr, i.valid, points)
    ready = _samples(tr, i.ready, points) if i.ready else [1] * len(points)
    data = {d.path.rpartition(".")[2]: (d, _samples(tr, d, points)) for d in i.data}
    out: list[Xfer] = []
    stall = idle = wait = 0
    for k in range(len(points)):
        v, r = valid[k], ready[k]
        if v == 1 and r == 1:
            out.append(Xfer(c0 + k, wait, {n: s[k] for n, (_, s) in data.items()}))
            wait = 0
        elif v == 1:
            stall += 1
            wait += 1
        else:
            idle += 1
    return out, {"cycles": len(points), "stalled": stall, "idle": idle}


def _range(tr: Trace, rng: str | None) -> tuple[int, int]:
    if not tr.clock:
        raise QueryError("txn counts cycles; the index has no clock")
    if rng is None and tr.reset:
        rng = "@reset.."
    t0, t1 = tr.range_ticks(rng)
    c0 = (tr.cycle_of(t0) or 0) if t0 is not None else 0
    c1 = tr.cycle_of(t1) if t1 is not None else len(tr.edges) - 1
    return c0, c1


def txn(tr: Trace, name: str | None, rng: str | None, radix: str, limit: int,
        to: str | None = None) -> Result:
    r = Result()
    if name is None:
        for i in find(tr):
            parts = [f"valid {i.valid.path.rpartition('.')[2]}"]
            if i.ready:
                parts.append(f"ready {i.ready.path.rpartition('.')[2]}")
            if i.data:
                parts.append("data " + " ".join(d.path.rpartition(".")[2] for d in i.data))
            r.lines.append(f"{i.name}  " + ", ".join(parts))
            r.records.append({"interface": i.name, "valid": i.valid.path,
                              "ready": i.ready.path if i.ready else None,
                              "data": [d.path for d in i.data]})
        if not r.lines:
            r.lines.append("no valid/ready interface found (names like x_valid, x_ready)")
        return r
    i = pick(tr, name)
    c0, c1 = _range(tr, rng)
    xs, st = transfers(tr, i, c0, c1)
    if to:
        return _latency(tr, i, xs, pick(tr, to), c0, c1, limit)
    shown = 0
    for x in xs:
        if limit and shown >= limit:
            r.lines.append(f"... {len(xs) - shown} more transfers (--limit 0, or a range)")
            break
        fields = "  ".join(f"{d.path.rpartition('.')[2]}="
                           f"{tr.fmt(d, x.data[d.path.rpartition('.')[2]], radix, both=False)}"
                           for d in i.data)
        wait = f"  (waited {x.wait})" if x.wait else ""
        r.lines.append(f"{'@' + str(x.cycle):>6}  {fields}{wait}".rstrip())
        r.records.append({"cycle": x.cycle, "wait": x.wait,
                          "data": {n: _json(v) for n, v in x.data.items()}})
        shown += 1
    waits = [x.wait for x in xs]
    n = len(xs)
    summary = (f"{i.name}: {n} transfer{'s' if n != 1 else ''} in {st['cycles']} cycles "
               f"({n / st['cycles']:.2f} per cycle)")
    if i.last is not None:
        lastn = i.last.path.rpartition(".")[2]
        packets = sum(1 for x in xs if x.data.get(lastn) == 1)
        summary += f", {packets} packets"
    if i.ready:
        summary += f"; stalled {st['stalled']} cycles"
        if n:
            summary += f", wait per transfer max {max(waits)} mean {sum(waits) / n:.2f}"
    summary += f"; idle {st['idle']} cycles"
    r.lines.append(summary)
    return r


def _latency(tr: Trace, a: Iface, xa: list[Xfer], b: Iface, c0: int, c1: int,
             limit: int) -> Result:
    """Cycles from each transfer (or packet, when a has last and b does not) on a to the
    transfer it pairs with on b, in order."""
    xb, _ = transfers(tr, b, c0, c1)
    starts = xa
    what = "transfer"
    if a.last is not None and b.last is None:
        lastn = a.last.path.rpartition(".")[2]
        first, starts = None, []
        for x in xa:
            first = first or x
            if x.data.get(lastn) == 1:
                starts.append(Xfer(first.cycle, 0, {"end": x.cycle}))
                first = None
        what = "packet"
    r = Result()
    lat = []
    for k, (s, e) in enumerate(zip(starts, xb, strict=False)):
        d = e.cycle - s.cycle
        end = s.data.get("end")
        lat.append(d)
        if not limit or k < limit:
            span = f"@{s.cycle}" + (f"..{end}" if end is not None and end != s.cycle else "")
            r.lines.append(f"{span:>10} -> @{e.cycle:<6} {d} cycles")
        r.records.append({"from": s.cycle, "to": e.cycle, "latency": d,
                          **({"last": end} if end is not None else {})})
    if limit and len(lat) > limit:
        r.lines.append(f"... {len(lat) - limit} more (--limit 0 shows all)")
    unmatched = len(starts) - len(lat)
    if lat:
        r.lines.append(f"{a.name} -> {b.name}: {len(lat)} {what}s, latency min {min(lat)} "
                       f"max {max(lat)} mean {sum(lat) / len(lat):.2f} cycles (from the "
                       f"{what}'s first transfer)" +
                       (f"; {unmatched} without an output by the end" if unmatched else ""))
    else:
        r.lines.append(f"{a.name} -> {b.name}: nothing to pair")
    return r
