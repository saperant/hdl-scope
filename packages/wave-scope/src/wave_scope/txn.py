"""Transactions on valid/ready interfaces, found by name, from cycle values.

An interface is a 1-bit valid (valid, vld, tvalid, req) with its ready (ready, rdy, gnt,
ack) in the same scope, the data the names sharing their prefix. The suffixes may differ
the way port directions do (valid_i with ready_o). A transfer is a cycle with both 1.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .query import Result, _json, _samples
from .trace import Point, QueryError, Trace, Var, internal

VALID = re.compile(r"^(?P<p>.*?)(?P<sep>_?)(?P<t>t?)(?P<v>valid|vld|req)"
                   r"(?P<suf>_[io]|_in|_out)?$", re.I)
READY = {"valid": ("ready", "rdy"), "vld": ("rdy", "ready"), "req": ("gnt", "ack")}
FLIP = {"_i": "_o", "_o": "_i", "_in": "_out", "_out": "_in", "": ""}
HANDSHAKE = re.compile(r"(t?(valid|vld|req|ready|rdy|gnt|ack))(_[io]|_in|_out)?$", re.I)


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
            kind = m.group("v").lower()
            stem = p + sep + t  # what precedes valid, the t of tvalid included
            ready = next((names[k] for r in READY[kind]
                          for k in (f"{stem}{r}{suf}", f"{stem}{r}{FLIP.get(suf, suf)}")
                          if k in names and names[k].width == 1), None)
            if kind == "req" and ready is None:
                continue  # a bare req is too common a name to be an interface alone
            last = names.get(f"{stem}last{suf}")
            # data: the names after the prefix; a prefix of one or two letters (a_, s_)
            # claims only names whose rest is also a known payload word, to keep a_valid
            # from taking every a_ signal of a module
            data = [x for k, x in sorted(names.items())
                    if p and k.startswith(p + sep) and x.width and not HANDSHAKE.search(k)
                    and (len(p) > 2 or _payload(k[len(p + sep):]))]
            out.append(Iface(scope, p + sep, v, ready, data, last))
    return out


PAYLOAD = re.compile(r"^t?(data|last|keep|strb|user|id|dest|addr|len|size|burst|prot|"
                     r"resp|cache|lock|qos|region|be|wdata|rdata|tag|opcode|op|cmd)"
                     r"(_[io]|_in|_out)?$", re.I)


def _payload(rest: str) -> bool:
    return bool(PAYLOAD.match(rest))


def explicit(tr: Trace, valid: str, ready: str | None, data: list[str]) -> Iface:
    """An interface named signal by signal (--valid, --ready, --data)."""
    v = tr.one(valid)
    rd = tr.one(ready) if ready else None
    ds = [tr.one(d) for d in data]
    last = next((d for d in ds if d.path.rpartition(".")[2].lower().endswith("last")), None)
    scope, _, n = v.path.rpartition(".")
    m = VALID.match(n)
    return Iface(scope, (m.group("p") + m.group("sep")) if m else n, v, rd, ds, last)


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
    index: int = 0  # the transfer's number on the interface, from the start of the trace


def transfers(tr: Trace, i: Iface, c0: int, c1: int, start: int | None = None
              ) -> tuple[list[Xfer], dict]:
    """The transfers in cycles c0..c1, numbered and with their waits counted from cycle
    start (default c0); the statistics and the protocol rules are of c0..c1 only."""
    s0 = c0 if start is None else min(start, c0)
    points = [tr.sample_tick(Point(cycle=n)) for n in range(s0, c1 + 1)]
    valid = _samples(tr, i.valid, points)
    ready = _samples(tr, i.ready, points) if i.ready else [1] * len(points)
    data = {d.path.rpartition(".")[2]: (d, _samples(tr, d, points)) for d in i.data}
    out: list[Xfer] = []
    stall = idle = wait = 0
    rules: list[tuple[int, str]] = []
    count = 0
    for k in range(len(points)):
        v, r = valid[k], ready[k]
        inside = s0 + k >= c0
        if not inside:
            if v == 1 and r == 1:
                count += 1
                wait = 0
            elif v == 1:
                wait += 1
            else:
                wait = 0
            continue
        if k and valid[k - 1] == 1 and ready[k - 1] != 1:  # stalled the cycle before
            if v != 1:
                rules.append((s0 + k, f"{_n(i.valid)} dropped while stalled: valid fell "
                                      f"before {_n(i.ready)} took the transfer"))
            else:
                moved = [n for n, (_, smp) in data.items() if smp[k] != smp[k - 1]]
                if moved:
                    rules.append((s0 + k, f"{', '.join(moved)} changed while stalled "
                                          f"({_n(i.valid)} high, {_n(i.ready)} low)"))
        if v == 1 and r == 1:
            out.append(Xfer(s0 + k, wait, {n: smp[k] for n, (_, smp) in data.items()},
                            count))
            count += 1
            wait = 0
        elif v == 1:
            stall += 1
            wait += 1
        else:
            idle += 1
            wait = 0
    return out, {"cycles": c1 - c0 + 1, "stalled": stall, "idle": idle, "rules": rules}


def _n(v: Var | None) -> str:
    return v.path.rpartition(".")[2] if v is not None else "ready"


def _range(tr: Trace, rng: str | None) -> tuple[int, int]:
    if not tr.clock:
        raise QueryError("txn counts cycles; the index has no clock")
    if rng is None and tr.reset:
        rng = "@reset.."
    t0, t1 = tr.range_ticks(rng)
    c0 = (tr.cycle_of(t0) or 0) if t0 is not None else 0
    c1 = tr.cycle_of(t1) if t1 is not None else len(tr.edges) - 1
    return c0, c1


def _listing(tr: Trace, r: Result) -> Result:
    for i in find(tr):
        parts = [f"valid {_n(i.valid)}"]
        if i.ready:
            parts.append(f"ready {_n(i.ready)}")
        if i.data:
            parts.append("data " + " ".join(_n(d) for d in i.data))
        r.lines.append(f"{i.name}  " + ", ".join(parts))
        r.records.append({"interface": i.name, "valid": i.valid.path,
                          "ready": i.ready.path if i.ready else None,
                          "data": [d.path for d in i.data]})
    if not r.lines:
        r.lines.append("no valid/ready interface found (names like x_valid/x_ready, x_vld/x_rdy, "
                       "x_req/x_gnt; or name them: --valid SIG --ready SIG --data SIG)")
    return r


def txn(tr: Trace, name: str | None, rng: str | None, radix: str, limit: int,
        to: str | None = None, valid: str | None = None, ready: str | None = None,
        data: list[str] | None = None, expect: str | None = None) -> Result:
    r = Result()
    if valid:
        i = explicit(tr, valid, ready, data or [])
    elif name is None:
        return _listing(tr, r)
    else:
        i = pick(tr, name)
        if data:
            i.data = [tr.one(d) for d in data]
    c0, c1 = _range(tr, rng)
    xs, st = transfers(tr, i, c0, c1, start=0)
    if to:
        return _latency(tr, i, xs, pick(tr, to), c0, c1, limit)
    shown = 0
    for x in xs:
        if limit and shown >= limit:
            r.lines.append(f"... {len(xs) - shown} more transfers (--limit 0, or a range)")
            break
        fields = "  ".join(f"{_n(d)}={tr.fmt(d, x.data[_n(d)], radix, both=False)}"
                           for d in i.data)
        wait = f"  (waited {x.wait})" if x.wait else ""
        r.lines.append(f"{'#' + str(x.index):>5} {'@' + str(x.cycle):>6}  {fields}{wait}"
                       .rstrip())
        r.records.append({"index": x.index, "cycle": x.cycle, "wait": x.wait,
                          "data": {n: _json(v) for n, v in x.data.items()}})
        shown += 1
    waits = [x.wait for x in xs]
    n = len(xs)
    summary = (f"{i.name}: {n} transfer{'s' if n != 1 else ''} in {st['cycles']} cycles "
               f"({n / st['cycles']:.2f} per cycle)")
    if i.last is not None:
        packets = sum(1 for x in xs if x.data.get(_n(i.last)) == 1)
        summary += f", {packets} packets"
    if i.ready:
        summary += f"; stalled {st['stalled']} cycles"
        if n:
            summary += f", wait per transfer max {max(waits)} mean {sum(waits) / n:.2f}"
    summary += f"; idle {st['idle']} cycles"
    r.lines.append(summary)
    rules = st["rules"]
    for c, text in rules[:limit or None]:
        r.lines.append(f"  rule @{c}: {text}")
    if limit and len(rules) > limit:
        r.lines.append(f"  ... {len(rules) - limit} more rule breaks")
    findings = len(rules)
    if expect:
        findings += _expect(tr, i, xs, expect, radix, limit, r)
    r.findings = findings
    return r


def _expect_rows(path: str, names: list[str]) -> list[dict]:
    """An expected-transfers file: a transfer a line, its values in data order or as
    name=value; # starts a comment."""
    try:
        text = open(path).read()
    except OSError as e:
        raise QueryError(f"--expect {path}: {e}") from e
    rows = []
    for k, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].split()
        if not line:
            continue
        row = {}
        for j, tok in enumerate(line):
            key, eq, val = tok.partition("=")
            if not eq:
                if j >= len(names):
                    raise QueryError(f"--expect {path}:{k}: more values than data signals "
                                     f"({', '.join(names)})")
                key, val = names[j], tok
            elif key not in names:
                raise QueryError(f"--expect {path}:{k}: {key} is not a data signal "
                                 f"({', '.join(names)})")
            try:
                row[key] = int(val.replace("_", ""), 0)
            except ValueError:
                row[key] = val  # a label, or x
        rows.append(row)
    return rows


def _expect(tr: Trace, i: Iface, xs: list[Xfer], path: str, radix: str, limit: int,
            r: Result) -> int:
    names = [_n(d) for d in i.data]
    rows = _expect_rows(path, names)
    by_name = {_n(d): d for d in i.data}
    bad = 0
    for k, (want, x) in enumerate(zip(rows, xs, strict=False)):
        diffs = []
        for key, wv in want.items():
            got = x.data.get(key)
            d = by_name[key]
            shown = tr.fmt(d, got, radix, both=False)
            if isinstance(wv, str):
                ok = wv in (shown, tr.label(d, got) or "")
            else:
                ok = got == wv
            if not ok:
                diffs.append(f"{key}={shown}, expected {wv if isinstance(wv, str) else hex(wv)}")
        if diffs:
            bad += 1
            if not limit or bad <= limit:
                r.lines.append(f"  expect #{x.index} @{x.cycle} (line {k + 1}): "
                               + "; ".join(diffs))
            r.records.append({"expect": k + 1, "index": x.index, "cycle": x.cycle,
                              "differs": diffs})
    if limit and bad > limit:
        r.lines.append(f"  ... {bad - limit} more mismatches")
    extra = len(xs) - len(rows)
    if extra > 0:
        r.lines.append(f"  expect: {extra} transfer{'s' if extra > 1 else ''} more than the "
                       f"{len(rows)} expected, from #{xs[len(rows)].index} "
                       f"@{xs[len(rows)].cycle}")
    elif extra < 0:
        r.lines.append(f"  expect: {-extra} expected transfer{'s' if extra < -1 else ''} "
                       f"missing; the trace has {len(xs)}")
    r.lines.append(f"  expect: {len(rows)} expected, {min(len(rows), len(xs)) - bad} matched"
                   + (f", {bad} differ" if bad else ""))
    return bad + abs(extra)


def _id_field(i: Iface) -> str | None:
    """The data name that is a transaction id (arid, rid, tid, ...), if exactly one."""
    ids = [_n(d) for d in i.data if re.search(r"(^|_|[a-z])id(_[io]|_in|_out)?$",
                                               _n(d)[len(i.prefix):] or _n(d), re.I)]
    return ids[0] if len(ids) == 1 else None


def _latency(tr: Trace, a: Iface, xa: list[Xfer], b: Iface, c0: int, c1: int,
             limit: int) -> Result:
    """Cycles from each transfer (or packet, when a has last and b does not) on a to the
    transfer it pairs with on b: in order, or in order per id when both carry one (AXI
    ar/r, aw/b), so that out-of-order responses pair with their requests."""
    xb, _ = transfers(tr, b, c0, c1, start=0)
    starts = xa
    what = "transfer"
    if a.last is not None and b.last is None:
        lastn = _n(a.last)
        first, starts = None, []
        for x in xa:
            first = first or x
            if x.data.get(lastn) == 1:
                starts.append(Xfer(first.cycle, 0, {"end": x.cycle}, first.index))
                first = None
        what = "packet"
    ida, idb = _id_field(a), _id_field(b)
    if b.last is not None and a.last is None:  # a request, answered by a burst: its end
        ends = [x for x in xb if x.data.get(_n(b.last)) == 1]
    else:
        ends = xb
    pairs: list[tuple[Xfer, Xfer]] = []
    if ida and idb:
        queues: dict = {}
        for s in starts:
            queues.setdefault(s.data.get(ida), []).append(s)
        for e in ends:
            q = queues.get(e.data.get(idb))
            if q:
                pairs.append((q.pop(0), e))
        pairs.sort(key=lambda p: p[0].cycle)
        unmatched = sum(len(q) for q in queues.values())
    else:
        pairs = list(zip(starts, ends, strict=False))
        unmatched = len(starts) - len(pairs)
    r = Result()
    lat = []
    for k, (s, e) in enumerate(pairs):
        d = e.cycle - s.cycle
        end = s.data.get("end")
        lat.append(d)
        if not limit or k < limit:
            span = f"@{s.cycle}" + (f"..{end}" if end is not None and end != s.cycle else "")
            tag = f"  {ida}={s.data.get(ida)}" if ida and idb else ""
            r.lines.append(f"{'#' + str(s.index):>5} {span:>10} -> @{e.cycle:<6} "
                           f"{d} cycles{tag}")
        r.records.append({"index": s.index, "from": s.cycle, "to": e.cycle, "latency": d,
                          **({"last": end} if end is not None else {}),
                          **({"id": _json(s.data.get(ida))} if ida and idb else {})})
    if limit and len(lat) > limit:
        r.lines.append(f"... {len(lat) - limit} more (--limit 0 shows all)")
    how = f", paired by {ida}/{idb}" if ida and idb else ""
    if lat:
        r.lines.append(f"{a.name} -> {b.name}: {len(lat)} {what}s{how}, latency min {min(lat)} "
                       f"max {max(lat)} mean {sum(lat) / len(lat):.2f} cycles" +
                       (" (from the packet's first transfer)" if what == "packet" else "") +
                       (f"; {unmatched} without an output by the end" if unmatched else ""))
    else:
        r.lines.append(f"{a.name} -> {b.name}: nothing to pair")
    return r
