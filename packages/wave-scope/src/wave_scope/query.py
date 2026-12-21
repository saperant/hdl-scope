"""The commands: each returns records, and lines for the terminal."""

from __future__ import annotations

import bisect
import fnmatch
import os
from dataclasses import dataclass, field

from . import expr as ex
from .trace import UNITS, Point, QueryError, Trace, Var, internal
from .values import Text, Value, fmt, is_known


@dataclass
class Result:
    lines: list[str] = field(default_factory=list)
    records: list[dict] = field(default_factory=list)
    findings: int = 0  # what --fail counts: failed checks, signals with x, differences


def status(tr: Trace) -> Result:
    m = tr.meta
    n_vars, n_sig = tr.con.execute("SELECT count(*), count(DISTINCT sid) FROM var").fetchone()
    n_chg = tr.con.execute("SELECT count(*) FROM chg").fetchone()[0]
    stale = ""
    try:
        st = os.stat(m["trace"])
        if repr(st.st_mtime) != m["trace_mtime"] or str(st.st_size) != m["trace_size"]:
            stale = "  STALE: the trace changed since; run `wave-scope rebuild`"
    except OSError:
        stale = "  the trace file is gone"
    r = Result()
    r.lines.append(f"trace {m['trace']} ({m['format']}), built {m['built']}{stale}")
    r.lines.append(f"{n_vars} names of {n_sig} signals, {n_chg} changes, "
                   f"time 0..{tr.fmt_tick(tr.end)} in ticks of {m['factor']}{m['unit']}"
                   if m["unit"] in UNITS else
                   f"time 0..{tr.end} ticks (no $timescale: give times as @Nt)")
    if tr.clock:
        period = ""
        if len(tr.edges) > 1:
            period = f", period {tr.fmt_tick(tr.edges[1] - tr.edges[0])}"
        kind = "rising" if tr.edge == "pos" else "falling"
        r.lines.append(f"cycles: {len(tr.edges)} {kind} edges of {tr.clock}{period}; "
                       f"@N is cycle N")
    else:
        r.lines.append("cycles: no clock found; @ takes a time (@120ns) or ticks "
                       "(`wave-scope rebuild --clock SIG` names one)")
    part = []
    if m.get("scopes"):
        part.append(f"only {m['scopes']} (and clocks, resets)")
    if m.get("from") or m.get("to"):
        part.append(f"only {m.get('from') or 'the start'}..{m.get('to') or 'the end'}")
    if part:
        r.lines.append("indexed: " + "; ".join(part))
    if tr.reset:
        level = "high" if m.get("reset_active") == "1" else "low"
        r.lines.append(f"reset: {tr.reset}, active {level}, released "
                       f"{tr.fmt_point(tr.reset_point())} (@reset)")
    others = []
    for cid, path, edge in tr.clocks:
        if path == tr.clock or edge != "pos":
            continue
        n = len(tr.clock_edges(cid))
        others.append(f"{path} ({n} cycles)")
    if others:
        r.lines.append("other clocks: " + ", ".join(others) +
                       "; @SIG:N names their cycles, --domain SIG counts in one")
    r.records.append({"trace": m["trace"], "format": m["format"], "names": n_vars,
                      "signals": n_sig, "changes": n_chg, "unit": m["unit"],
                      "factor": int(m["factor"]), "end": tr.end, "clock": tr.clock,
                      "cycles": len(tr.edges), "clocks": m.get("clocks", "").split(),
                      "stale": bool(stale), "reset": tr.reset,
                      "reset_end": tr.reset_point().cycle if tr.reset and tr.clock else None})
    return r


def signals(tr: Trace, pattern: str | None, limit: int) -> Result:
    r = Result()
    if pattern:
        hit = tr.find(pattern if any(c in pattern for c in "*?") else f"*{pattern}*")
    else:
        hit = tr._vars("1", ())
    for v in hit[:limit or None]:
        w = f"[{v.width - 1}:0]" if v.width and v.width > 1 else ""
        r.lines.append(f"{v.path}{w}  {v.kind}")
        r.records.append({"path": v.path, "width": v.width, "kind": v.kind})
    if limit and len(hit) > limit:
        r.lines.append(f"... {len(hit) - limit} more (--limit 0 shows all)")
    if not hit:
        r.lines.append(f"no signal matches {pattern}")
    return r


def value(tr: Trace, names: list[str], at: str, radix: str) -> Result:
    p = tr.parse_at(at)
    r = Result()
    for name in names:
        v = tr.one(name)
        cur = tr.at(v, p)
        set_at, before = tr.since(v, p)
        where = tr.fmt_point(p)
        if cur is None:
            r.lines.append(f"{v.shown} has no value {where} (no change recorded by then)")
        else:
            tail = []
            if set_at is not None:
                tail.append(f"since {tr.fmt_at(set_at)}")
            if before is not None:
                tail.append(f"before {tr.fmt(v, before, radix)}")
            extra = f" ({'; '.join(tail)})" if tail else ""
            r.lines.append(f"{v.shown} = {tr.fmt(v, cur, radix)} {where}{extra}")
        edge = tr.edge_at(p.tick) if p.tick is not None and tr.clock else None
        if edge is not None and edge > 0 and cur is not None:
            seen = tr.at(v, Point(cycle=edge - 1))
            r.lines.append(f"  {where} is rising edge {edge} of {tr.clock}: a check at that "
                           f"edge saw @{edge - 1} = {tr.fmt(v, seen, radix)}")
        rec = {"signal": v.shown, "at": where, "value": _json(cur),
               "since": set_at, "since_cycle": tr.cycle_of(set_at) if set_at is not None
               else None, "before": _json(before)}
        if edge is not None and edge > 0:
            rec["sampled_cycle"] = edge - 1
            rec["sampled"] = _json(tr.at(v, Point(cycle=edge - 1)))
        if tr.label(v, cur) is not None:
            rec["label"] = tr.label(v, cur)
        r.records.append(rec)
    return r


def _json(v: Value | None):
    return v if v is None or is_known(v) else str(v)


def changes(tr: Trace, name: str, rng: str | None, radix: str, limit: int,
            fold: bool = True) -> Result:
    v = tr.one(name)
    t0, t1 = tr.range_ticks(rng)
    hist = list(tr.history(v, t0, t1))
    r = Result()
    if t0 is not None:
        before = tr.raw_at(v.sid, t0, True)
        if before and (not hist or hist[0][0] != t0):
            hist.insert(0, (t0, v.apply(before[1])))
    shown = 0
    i = 0
    while i < len(hist):
        if limit and shown >= limit:
            r.lines.append(f"... {len(hist) - i} more changes (--limit 0, or a range @A..B)")
            break
        run = _fold(hist, i) if fold else 1
        t, val = hist[i]
        if run >= 4:
            r.lines.append(_run_line(tr, v, hist[i:i + run], radix))
            r.records.append({"from": t, "to": hist[i + run - 1][0], "count": run,
                              "folded": True, "first": _json(val),
                              "last": _json(hist[i + run - 1][1])})
            i += run
        else:
            r.lines.append(f"{tr.fmt_at(t):>10}  {tr.fmt(v, val, radix)}"
                           + (f"  ({tr.fmt_tick(t)})" if tr.clock else ""))
            rec = {"t": t, "cycle": tr.cycle_of(t), "value": _json(val)}
            if tr.label(v, val) is not None:
                rec["label"] = tr.label(v, val)
            r.records.append(rec)
            i += 1
        shown += 1
    if not hist:
        r.lines.append(f"{v.shown}: no change in the range")
    return r


def _fold(h: list[tuple[int, Value]], i: int) -> int:
    """How many changes from i on form one regular pattern (a count, a toggle)."""
    if i + 2 >= len(h):
        return 1
    (t0, a), (t1, b), (t2, c) = h[i], h[i + 1], h[i + 2]
    dt = t1 - t0
    if not (isinstance(a, int) and isinstance(b, int) and isinstance(c, int)):
        return 1
    if c == a and t2 - t1 == dt:  # toggling between two values
        n = 3
        while i + n < len(h) and h[i + n][1] == (a if n % 2 == 0 else b) \
                and h[i + n][0] - h[i + n - 1][0] == dt:
            n += 1
        return n
    step = b - a
    if step and c - b == step and t2 - t1 == dt:  # counting
        n = 3
        while i + n < len(h) and isinstance(h[i + n][1], int) \
                and h[i + n][1] - h[i + n - 1][1] == step \
                and h[i + n][0] - h[i + n - 1][0] == dt:
            n += 1
        return n
    return 1


def _run_line(tr: Trace, v: Var, run, radix: str) -> str:
    (t0, a), (t1, b) = run[0], run[1]
    tn, last = run[-1]
    dt = t1 - t0
    every = tr.fmt_tick(dt)
    if tr.clock and tr.cycle_of(t0) is not None:
        cyc = tr.cycle_of(t1) - tr.cycle_of(t0)
        every = f"{cyc} cycle{'s' if cyc != 1 else ''}" if cyc else every
    span = f"{tr.fmt_at(t0)}..{tr.fmt_at(tn).lstrip('@')}"
    if len(run) > 2 and run[2][1] == a:
        return (f"{span:>10}  {tr.fmt(v, a, radix)} <-> {tr.fmt(v, b, radix)} "
                f"every {every}, {len(run)} changes")
    step = b - a
    return (f"{span:>10}  {fmt(a, v.bits, radix)} .. {fmt(last, v.bits, radix)} "
            f"({'+' if step > 0 else ''}{step} every {every}, {len(run)} changes)")


def when(tr: Trace, cond: str, rng: str | None, first: int | None, limit: int) -> Result:
    e = ex.parse(cond)
    vars_ = ex.bind(e, tr)
    uniq = {v.shown: v for v in vars_}
    t0, t1 = tr.range_ticks(rng)
    clocked = bool(tr.clock)
    back = ex.depth(e)
    if back and not clocked:
        raise QueryError("$past, $rose, $fell, $stable and $changed count cycles; the index "
                         "has no clock (`wave-scope rebuild --clock SIG`)")

    # Where each operand's sampled value changes: cycles with a clock, else ticks.
    def key_of(t: int) -> int:
        if not clocked:
            return t
        n = bisect.bisect_right(tr.edges, t) - 1
        return max(n, 0)

    series: dict[str, list[tuple[int, Value]]] = {}
    for name, v in uniq.items():
        pts: list[tuple[int, Value]] = []
        for t, val in tr.history(v):
            k = key_of(t)
            if pts and pts[-1][0] == k:
                pts[-1] = (k, val)
            else:
                pts.append((k, val))
        series[name] = pts
    lo = key_of(t0) if t0 is not None else 0
    hi = (len(tr.edges) - 1 if clocked else tr.end) if t1 is None else key_of(t1)
    # The sweep takes every change up to a key, so the window's first key sees the values
    # set before it.
    # Looking back d cycles, the condition can change up to d cycles after an operand does.
    changed = {k for pts in series.values() for k, _ in pts}
    keys = sorted({k + i for k in changed for i in range(back + 1) if lo < k + i <= hi} | {lo})
    pkeys = {n: [k for k, _ in pts] for n, pts in series.items()}

    here = lo

    def past(name: str, n: int) -> Value | None:
        if here - n < 0:
            return None
        i = bisect.bisect_right(pkeys[name], here - n) - 1
        return series[name][i][1] if i >= 0 else None
    env = ex.Env({}, past)

    idx = {n: 0 for n in series}
    cur: dict[str, Value | None] = {n: None for n in series}
    runs: list[list[int]] = []
    unknown = 0
    total = 0
    for j, k in enumerate(keys):
        for n, pts in series.items():
            i = idx[n]
            while i < len(pts) and pts[i][0] <= k:
                cur[n] = pts[i][1]
                i += 1
            idx[n] = i
        end = (keys[j + 1] - 1) if j + 1 < len(keys) else hi
        here = k
        env.now = cur
        res = ex.truth(e, env)
        span = end - k + 1
        if res is None:
            unknown += span
        elif res:
            total += span
            if runs and runs[-1][1] == k - 1:
                runs[-1][1] = end
            else:
                runs.append([k, end])
    r = Result()
    cap = first if first is not None else limit
    for a, b in runs[:cap or None]:
        if clocked:
            n = b - a + 1
            r.lines.append(f"@{a}" if a == b else f"@{a}..{b}  ({n} cycles)")
        else:
            r.lines.append(f"@{tr.fmt_tick(a)}" + ("" if a == b else
                                                    f"..{tr.fmt_tick(b)}"))
        r.records.append({"from": a, "to": b})
    if cap and len(runs) > cap and first is None:
        r.lines.append(f"... {len(runs) - cap} more runs (--limit 0 shows all)")
    def amount(n: int) -> str:
        return f"{n} cycle{'s' if n != 1 else ''}" if clocked else tr.fmt_tick(n)
    summary = f"{len(runs)} run{'s' if len(runs) != 1 else ''}, {amount(total)} in all"
    if unknown:
        summary += f"; unknown (x or z in an operand) for {amount(unknown)}, not counted"
    if not runs:
        r.lines.append(f"never: {summary}")
    elif first is None:
        r.lines.append(summary)
    return r


def _cycle_series(tr: Trace, v: Var, rng: str | None) -> tuple[int, list[Value | None]]:
    """(first cycle, the value at each cycle) over a range of cycles."""
    t0, t1 = tr.range_ticks(rng)
    c0 = tr.cycle_of(t0) if t0 is not None else 0
    c0 = c0 or 0
    c1 = tr.cycle_of(t1) if t1 is not None else len(tr.edges) - 1
    points = [tr.sample_tick(Point(cycle=n)) for n in range(c0, (c1 or 0) + 1)]
    return c0, _samples(tr, v, points)


def cover(tr: Trace, name: str, rng: str | None, radix: str, limit: int) -> Result:
    """The values a signal took, cycles in each, and the transitions between them."""
    if not tr.clock:
        raise QueryError("cover counts cycles; the index has no clock")
    if rng is None and tr.reset:
        rng = "@reset.."
    v = tr.one(name)
    c0, vals = _cycle_series(tr, v, rng)
    count: dict = {}
    first: dict = {}
    trans: dict = {}
    prev = object()
    for i, val in enumerate(vals):
        key = _json(val)
        count[key] = count.get(key, 0) + 1
        first.setdefault(key, c0 + i)
        if i and key != prev:
            trans[(prev, key)] = trans.get((prev, key), 0) + 1
        prev = key

    def show(k) -> str:
        if isinstance(k, str) and not isinstance(k, Text):
            return fmt(k, v.bits, radix)
        return tr.fmt(v, k, radix, both=False)
    r = Result()
    where = f" in {rng}" if rng else ""
    r.lines.append(f"{v.shown}: {len(count)} value{'s' if len(count) != 1 else ''} over "
                   f"{len(vals)} cycles{where}, {sum(trans.values())} transitions")
    order = sorted(count, key=lambda k: (-count[k], first[k]))
    for k in order[:limit or None]:
        r.lines.append(f"  {show(k):>12}  {count[k]:>6} cycles  first @{first[k]}")
    if limit and len(order) > limit:
        r.lines.append(f"  ... {len(order) - limit} more values (--limit 0 shows all)")
    labels = tr.enums.get(v.sid, {}) if v.hi is None else {}
    missing = [lab for val, lab in sorted(labels.items()) if val not in count]
    if missing:
        r.lines.append(f"  never: {' '.join(missing)}")
    if len(count) <= 32:
        r.lines.append("transitions:")
        for (a, b), n in sorted(trans.items(), key=lambda x: -x[1])[:limit or None]:
            r.lines.append(f"  {show(a):>12} -> {show(b):<12}  {n}")
        if labels:
            seen = {(a, b) for a, b in trans}
            never = [f"{labels[a]}->{labels[b]}" for a in labels for b in labels
                     if a != b and a in count and b in count and (a, b) not in seen]
            if never:
                r.lines.append(f"  never taken, between values seen: {' '.join(never)}")
    r.records.append({"signal": v.shown, "cycles": len(vals),
                      "values": [{"value": k, "cycles": count[k], "first": first[k],
                                  **({"label": labels[k]} if k in labels else {})}
                                 for k in order],
                      "transitions": [{"from": a, "to": b, "count": n}
                                      for (a, b), n in trans.items()],
                      "never": missing})
    return r


def toggles(tr: Trace, pattern: str | None, rng: str | None, limit: int) -> Result:
    """Signals, or bits of them, that never rose or never fell."""
    if rng is None and tr.reset:
        rng = "@reset.."
    t0, t1 = tr.range_ticks(rng)
    if pattern:
        cands = tr.find(pattern if any(c in pattern for c in "*?") else f"*{pattern}*")
    else:
        cands = tr._vars("width IS NOT NULL", ())
    by_sid: dict[int, Var] = {}
    for v in sorted(cands, key=lambda v: (len(v.path), v.path)):
        if v.width and v.kind != "parameter":
            if not internal(v.path):
                by_sid.setdefault(v.ident, v)
    found = []
    for sid, v in by_sid.items():
        w = v.width
        full = (1 << w) - 1
        rose = fell = 0
        start = tr.raw_at(sid, t0, True) if t0 is not None else None
        prev = start[1] if start else None
        changed = False
        for _, val in tr.history(Var(v.path, w, v.kind, sid), t0, t1):
            if prev is not None and val != prev:
                changed = True
            if isinstance(prev, int) and isinstance(val, int):  # to or from x: no toggle
                rose |= ~prev & val & full
                fell |= prev & ~val & full
            prev = val
        if rose == full and fell == full:
            continue
        found.append((v, rose, fell, changed))
    r = Result()

    def bits(mask: int, w: int) -> str:
        """Bit positions not in mask, as ranges: 7:4 1."""
        out, i = [], w - 1
        while i >= 0:
            if not mask >> i & 1:
                j = i
                while j - 1 >= 0 and not mask >> (j - 1) & 1:
                    j -= 1
                out.append(f"{i}:{j}" if i != j else f"{i}")
                i = j - 1
            else:
                i -= 1
        return " ".join(out)
    never = [f for f in found if not f[3]]
    partial = [f for f in found if f[3]]
    for v, rose, fell, changed in (never + partial)[:limit or None]:
        full = (1 << v.width) - 1
        if not changed:
            what = "never changed"
        else:
            parts = []
            if rose != full:
                parts.append(f"never rose: [{bits(rose, v.width)}]" if v.width > 1
                             else "never rose")
            if fell != full:
                parts.append(f"never fell: [{bits(fell, v.width)}]" if v.width > 1
                             else "never fell")
            what = "; ".join(parts)
            if not rose and not fell:
                what += " (it changed only to or from x or z)"
        r.lines.append(f"{v.path}  {what}")
        r.records.append({"signal": v.path, "width": v.width, "rose": rose, "fell": fell})
    if limit and len(found) > limit:
        r.lines.append(f"... {len(found) - limit} more (--limit 0 shows all)")
    where = f" in {rng}" if rng else ""
    r.lines.append(f"{len(by_sid) - len(found)} of {len(by_sid)} signals toggled every bit "
                   f"both ways{where}; {len(never)} never changed")
    return r


def glitches(tr: Trace, pattern: str | None, rng: str | None, limit: int) -> Result:
    """Signals that change more than once within a cycle: what cycle values do not show."""
    if not tr.clock:
        raise QueryError("glitches needs a clock: there are no cycles to look within")
    t0, t1 = tr.range_ticks(rng)
    if pattern:
        cands = tr.find(pattern if any(c in pattern for c in "*?") else f"*{pattern}*")
    else:
        cands = tr._vars("1", ())
    clock_paths = {c[1] for c in tr.clocks}
    clock_sids = {v.sid for v in tr._vars("1", ()) if v.path in clock_paths}
    by_sid: dict[int, Var] = {}
    for v in sorted(cands, key=lambda v: (len(v.path), v.path)):
        if v.sid not in clock_sids:
            if not internal(v.path):
                by_sid.setdefault(v.ident, v)
    found = []
    for sid, v in by_sid.items():
        q = "SELECT t, v FROM chg WHERE sid=?"
        args: list = [sid]
        if t0 is not None:
            q += " AND t>=?"
            args.append(t0)
        if t1 is not None:
            q += " AND t<=?"
            args.append(t1)
        per: dict[int, list[str]] = {}
        before: dict[int, str | None] = {}
        prev = None
        for t, val in tr.con.execute(q + " ORDER BY t", args):
            n = tr.cycle_of(t)
            if n is not None:
                if n not in per:
                    before[n] = prev
                per.setdefault(n, []).append(val)
            prev = val
        multi = {n: vals for n, vals in per.items() if len(vals) > 1}
        if not multi:
            continue
        # a pulse: the value the next edge samples is the one it had before the cycle
        hidden = [n for n, vals in multi.items() if vals[-1] == before[n]]
        found.append((min(multi), v, multi, hidden))
    found.sort(key=lambda f: (f[0], f[1].path))
    r = Result()
    for _, v, multi, hidden in found[:limit or None]:
        cyc = sorted(multi)
        shown = " ".join(f"@{n}" for n in cyc[:8]) + (" ..." if len(cyc) > 8 else "")
        tail = ""
        if hidden:
            hs = sorted(hidden)
            tail = "; pulses the clock does not see at " + " ".join(f"@{n}" for n in hs[:8]) \
                + (" ..." if len(hs) > 8 else "")
        r.lines.append(f"{v.path}  {len(cyc)} cycle{'s' if len(cyc) != 1 else ''} with more "
                       f"than one change: {shown}{tail}")
        r.records.append({"signal": v.path, "cycles": {n: len(multi[n]) for n in cyc},
                          "hidden": sorted(hidden)})
    if limit and len(found) > limit:
        r.lines.append(f"... {len(found) - limit} more (--limit 0 shows all)")
    r.findings = len(found)
    if not found:
        r.lines.append(f"no signal changes more than once within a cycle of {tr.clock} "
                       f"({len(by_sid)} signals; clocks left out)")
    return r


def scopes(tr: Trace, pattern: str | None, limit: int) -> Result:
    """The instance tree, with how many signals each scope holds."""
    counts: dict[str, list[int]] = {}
    for scope, kind, n in tr.con.execute(
            "SELECT scope, kind = 'parameter', count(*) FROM var GROUP BY 1, 2"):
        c = counts.setdefault(scope, [0, 0])
        c[1 if kind else 0] += n
    every = set(counts)
    for sc in list(counts):
        parts = sc.split(".")
        every.update(".".join(parts[:i]) for i in range(1, len(parts)))
    names = sorted(s for s in every if s)
    if pattern:
        pat = pattern if any(c in pattern for c in "*?") else f"*{pattern}*"
        keep = {s for s in names if fnmatch.fnmatchcase(s, pat)}
        names = [s for s in names if s in keep or any(k.startswith(s + ".") for k in keep)]
    r = Result()
    for sc in names[:limit or None]:
        n, params = counts.get(sc, [0, 0])
        depth = sc.count(".")
        what = f"{n} signal{'s' if n != 1 else ''}" if n else ""
        if params:
            what += f"{', ' if what else ''}{params} parameter{'s' if params != 1 else ''}"
        leaf = sc.rpartition(".")[2]
        r.lines.append(f"{'  ' * depth}{leaf:<{max(24 - 2 * depth, len(leaf))}}  {what}".rstrip())
        r.records.append({"scope": sc, "signals": n, "parameters": params})
    if limit and len(names) > limit:
        r.lines.append(f"... {len(names) - limit} more (--limit 0 shows all)")
    return r


def ports(tr: Trace, inst: str, at: str | None, radix: str) -> Result:
    """The ports of an instance with their directions, and their values at a place."""
    scs = [s for (s,) in tr.con.execute("SELECT DISTINCT scope FROM var")]
    hit = [s for s in scs if s == inst or s.endswith("." + inst)
           or fnmatch.fnmatchcase(s, inst)]
    if not hit:
        raise QueryError(f"{inst}: no such instance (`wave-scope scopes` lists them)")
    if len(hit) > 1:
        raise QueryError(f"{inst} is ambiguous; it names:\n  " + "\n  ".join(sorted(hit)[:12]))
    sc = hit[0]
    p = tr.parse_at(at) if at else None
    rows = tr.con.execute("SELECT path, name, width, kind, direction, sid FROM var "
                          "WHERE scope=? ORDER BY id", (sc,)).fetchall()
    known_dirs = any(d in ("input", "output", "inout") for *_, d, _ in rows)
    r = Result()
    params = [x for x in rows if x[3] == "parameter"]
    out = []
    for path, name, width, kind, direction, sid in rows:
        if kind == "parameter":
            continue
        if known_dirs:
            if direction not in ("input", "output", "inout"):
                continue
            d = direction
        else:
            # Without directions (Icarus), a port is a signal the scope shares with the
            # scope above it: the net it is connected to.
            parent = sc.rpartition(".")[0]
            up = tr.con.execute("SELECT 1 FROM var WHERE sid=? AND scope=? LIMIT 1",
                                (sid, parent)).fetchone()
            if up:
                d = "port"
            elif kind == "wire":
                d = "wire?"  # a port connected to an expression, or an internal net
            else:
                continue
        out.append((path, name, width, d, sid))
    if not known_dirs:
        out.sort(key=lambda o: o[3] != "port")
    r.lines.append(f"{sc}" + (f" {tr.fmt_point(p)}" if p else "") +
                   ("" if known_dirs else "  (the trace has no directions: `port` is a signal "
                    "shared with the scope above, `wire?` a net that may be a port)"))
    nw = max([len(o[1]) + (len(f"[{o[2] - 1}:0]") if o[2] and o[2] > 1 else 0)
              for o in out] + [1])
    for path, name, width, d, sid in out:
        v = Var(path, width, "", sid)
        label = name + (f"[{width - 1}:0]" if width and width > 1 else "")
        rec = {"port": path, "direction": d, "width": width}
        line = f"  {d:<6}  {label:<{nw}}"
        if p is not None:
            val = tr.at(v, p)
            line += f"  {tr.fmt(v, val, radix)}"
            rec["value"] = _json(val)
        r.lines.append(line.rstrip())
        r.records.append(rec)
    for path, name, width, _kind, _dir, sid in params:
        v = Var(path, width, "", sid)
        val = tr.at(v, Point(tick=tr.end))
        r.lines.append(f"  param   {name} = {fmt(val, None, 'dec')}")
        r.records.append({"parameter": path, "value": _json(val)})
    if not out:
        r.lines.append("  (no ports found)")
    return r


def _excluded(path: str, patterns) -> bool:
    import fnmatch
    return any(fnmatch.fnmatchcase(path, p) or fnmatch.fnmatchcase(path, "*." + p)
               for p in patterns)


def xcheck(tr: Trace, pattern: str | None, rng: str | None, limit: int,
           exclude: list[str] = ()) -> Result:
    """Signals with x or z bits in the cycles asked about (default: from @reset on), but
    those whose path matches an exclude pattern."""
    if rng is None and tr.reset:
        rng = "@reset.."
    t0, t1 = tr.range_ticks(rng)
    if pattern:
        pat = pattern if any(c in pattern for c in "*?") else f"*{pattern}*"
        cands = tr.find(pat)
    else:
        cands = tr._vars("width IS NOT NULL", ())
    by_sid: dict[int, Var] = {}
    for v in sorted(cands, key=lambda v: (len(v.path), v.path)):
        if v.width is not None:
            if not internal(v.path) and not _excluded(v.path, exclude):
                by_sid.setdefault(v.ident, v)
    bad = {sid for (sid,) in tr.con.execute("SELECT DISTINCT sid FROM chg WHERE v LIKE 'u%'")}
    clocked = bool(tr.clock)
    last = len(tr.edges) - 1 if clocked else tr.end
    lo = (tr.cycle_of(t0) or 0 if clocked else t0) if t0 is not None else 0
    hi = (tr.cycle_of(t1) if clocked else t1) if t1 is not None else last
    found = []
    for sid, v in by_sid.items():
        if sid not in bad:
            continue
        rows = tr.con.execute("SELECT t, v FROM chg WHERE sid=? ORDER BY t", (sid,)).fetchall()
        runs: list[list[int]] = []
        for i, (t, val) in enumerate(rows):
            if not val.startswith("u"):
                continue
            nxt = rows[i + 1][0] if i + 1 < len(rows) else None
            if clocked:
                a = tr.cycle_of(t)
                a = 0 if a is None else a
                b = (tr.cycle_of(nxt) - 1 if tr.cycle_of(nxt) is not None else -1) \
                    if nxt is not None else last
            else:
                a, b = t, (nxt - 1 if nxt is not None else last)
            a, b = max(a, lo), min(b, hi)
            if a > b:
                continue
            if runs and runs[-1][1] + 1 >= a:
                runs[-1][1] = max(runs[-1][1], b)
            else:
                runs.append([a, b])
        if runs:
            found.append((runs[0][0], v, runs))
    found.sort(key=lambda f: (f[0], f[1].path))
    r = Result()

    def place(n: int) -> str:
        return f"@{n}" if clocked else f"@{tr.fmt_tick(n)}"
    for first, v, runs in found[:limit or None]:
        total = sum(b - a + 1 for a, b in runs)
        amount = f"{total} cycle{'s' if total != 1 else ''}" if clocked else tr.fmt_tick(total)
        span = place(runs[0][0]) + ("" if runs[-1][1] == runs[0][0]
                                    else f"..{place(runs[-1][1]).lstrip('@')}")
        tail = ", to the end" if runs[-1][1] == hi and hi == last else ""
        r.lines.append(f"{v.path}  x {span} ({amount} in {len(runs)} "
                       f"run{'s' if len(runs) != 1 else ''}{tail})")
        r.records.append({"signal": v.path, "first": first, "runs": runs, "total": total,
                          "to_end": bool(tail)})
    if limit and len(found) > limit:
        r.lines.append(f"... {len(found) - limit} more (--limit 0 shows all)")
    r.findings = len(found)
    where = f" in {rng}" if rng else ""
    if not found:
        r.lines.append(f"no x or z{where} in {len(by_sid)} signals")
    else:
        r.lines.append(f"{len(found)} of {len(by_sid)} signals have x or z{where}")
    return r


def _columns(tr: Trace, names: list[str]) -> list[tuple[str, Var]]:
    """(header, variable) per column; a wildcard gives every signal it names."""
    cols: list[tuple[str, Var]] = []
    for name in names:
        if any(c in name for c in "*?"):
            hit = tr.find(name)
            if not hit:
                raise QueryError(f"{name}: no such signal in the trace")
            seen = set()
            hit = [v for v in hit if not (v.ident in seen or seen.add(v.ident))]
            prefix = os.path.commonprefix([v.path for v in hit]).rpartition(".")[0]
            for v in hit:
                head = v.shown[len(prefix) + 1:] if prefix and len(hit) > 1 else v.shown
                cols.append((head, v))
        else:
            cols.append((name, tr.one(name)))
    return cols


def _samples(tr: Trace, v: Var, points: list[tuple[int, bool]]) -> list[Value | None]:
    """The value at each (tick, strict) sample point, the points in time order."""
    if not points:
        return []
    lo = points[0][0]
    prior = tr.raw_at(v.sid, lo, True)
    prior_v = v.apply(prior[1]) if prior else None
    hist = list(tr.history(v, lo, points[-1][0]))
    times = [t for t, _ in hist]
    out = []
    for t, strict in points:
        i = (bisect.bisect_left if strict else bisect.bisect_right)(times, t)
        out.append(hist[i - 1][1] if i else prior_v)
    return out


def show(tr: Trace, names: list[str], rng: str | None, radix: str, limit: int,
         fold: bool = True) -> Result:
    """A table: one row per cycle (or per change time without a clock), a column per signal."""
    cols = _columns(tr, names)
    t0, t1 = tr.range_ticks(rng)
    if tr.clock:
        c0 = tr.cycle_of(t0) if t0 is not None else 0
        c0 = 0 if c0 is None else c0
        c1 = tr.cycle_of(t1) if t1 is not None else len(tr.edges) - 1
        rows = [(f"@{n}", n, None) for n in range(c0, (c1 if c1 is not None else -1) + 1)]
        points = [tr.sample_tick(Point(cycle=n)) for _, n, _ in rows]
    else:
        lo = t0 if t0 is not None else 0
        hi = t1 if t1 is not None else tr.end
        ts = sorted({lo} | {t for _, v in cols for t, _ in tr.history(v, lo, hi)})
        rows = [(f"@{tr.fmt_tick(t)}", None, t) for t in ts]
        points = [(t, False) for t in ts]
    vals = [_samples(tr, v, points) for _, v in cols]
    cells = [[tr.fmt(v, vals[j][i], radix, both=False) for j, (_, v) in enumerate(cols)]
             for i in range(len(rows))]
    heads = [h for h, _ in cols]
    widths = [max([len(heads[j])] + [len(c[j]) for c in cells]) for j in range(len(cols))]
    first = max([len("cycle")] + [len(r[0]) for r in rows])

    def line(lead: str, items: list[str]) -> str:
        return (f"{lead:>{first}}  " + "  ".join(f"{c:<{w}}" for c, w in
                                                zip(items, widths, strict=True))).rstrip()

    r = Result()
    r.lines.append(line("cycle" if tr.clock else "time", heads))
    i = shown = 0
    while i < len(rows):
        if limit and shown >= limit:
            r.lines.append(f"... {len(rows) - i} more rows (--limit 0, or a range @A..B)")
            break
        j = i + 1
        while fold and j < len(rows) and cells[j] == cells[i]:
            j += 1
        r.lines.append(line(rows[i][0], cells[i]))
        shown += 1
        if j - i > 2:
            last = rows[j - 1][0].lstrip("@")
            r.lines.append(f"{rows[i + 1][0]}..{last}".rjust(first) + "  (no change)")
            shown += 1
        else:
            j = i + 1
        for k in range(i, j):
            rec = {"cycle": rows[k][1]} if tr.clock else {"t": rows[k][2]}
            rec["values"] = {h: _json(vals[c][k]) for c, (h, _) in enumerate(cols)}
            labels = {h: tr.label(v, vals[c][k]) for c, (h, v) in enumerate(cols)
                      if tr.label(v, vals[c][k]) is not None}
            if labels:
                rec["labels"] = labels
            r.records.append(rec)
        i = j
    return r


__all__ = ["Result", "QueryError", "status", "signals", "value", "changes", "when", "show",
           "xcheck", "scopes", "ports", "glitches", "cover", "toggles"]
