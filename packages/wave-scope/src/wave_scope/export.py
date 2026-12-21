"""Signals out of the index: a CSV of cycle values, a smaller VCD, a GTKWave save file."""

from __future__ import annotations

import csv
import os

from .query import Result, _columns, _samples
from .trace import Point, QueryError, Trace, Var
from .values import Text, Value


def _raw(v: Value | None, width: int | None) -> str:
    if v is None:
        return "x"
    if isinstance(v, Text):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        return v
    return format(v, "x") if (width or 1) > 1 else str(v)


def _cycles(tr: Trace, rng: str | None) -> tuple[int, int]:
    t0, t1 = tr.range_ticks(rng)
    c0 = (tr.cycle_of(t0) or 0) if t0 is not None else 0
    c1 = tr.cycle_of(t1) if t1 is not None else len(tr.edges) - 1
    return c0, c1


def to_csv(tr: Trace, cols: list[tuple[str, Var]], rng: str | None, path: str) -> int:
    if not tr.clock:
        raise QueryError("--csv writes a row per cycle; the index has no clock (use --vcd)")
    c0, c1 = _cycles(tr, rng)
    points = [tr.sample_tick(Point(cycle=n)) for n in range(c0, c1 + 1)]
    vals = [_samples(tr, v, points) for _, v in cols]
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cycle", f"time_{tr.unit}"] + [h for h, _ in cols])
        for i, n in enumerate(range(c0, c1 + 1)):
            t = tr.edges[n] * tr.factor
            w.writerow([n, t] + [tr.label(v, vals[j][i]) or _raw(vals[j][i], v.bits)
                                 for j, (_, v) in enumerate(cols)])
    return c1 - c0 + 1


def _ident(n: int) -> str:
    chars = [chr(c) for c in range(33, 127)]
    out = ""
    n += 1
    while n:
        n, r = divmod(n - 1, len(chars))
        out = chars[r] + out
    return out


def to_vcd(tr: Trace, cols: list[tuple[str, Var]], rng: str | None, path: str) -> int:
    """The signals' changes in the range, at their own times, under their own scopes."""
    t0, t1 = tr.range_ticks(rng)
    seen: dict[str, Var] = {}
    for _, v in cols:
        seen.setdefault(v.path, Var(v.path, v.width, v.kind, v.sid))  # whole, not a select
    if tr.clock and tr.clock not in seen:
        cv = tr.one(tr.clock)
        seen[cv.path] = cv
    vs = sorted(seen.values(), key=lambda v: v.path)
    ids = {v.path: _ident(i) for i, v in enumerate(vs)}
    events: dict[int, list[str]] = {}

    def line(v: Var, val: Value | None) -> str:
        if isinstance(val, float):
            return f"r{val!r} {ids[v.path]}"
        if isinstance(val, Text):
            return f"s{str(val).replace(' ', '_')} {ids[v.path]}"
        bits = _raw(val, 1) if (v.width or 1) == 1 else (
            val if isinstance(val, str) else format(val or 0, "b"))
        if val is None:
            bits = "x"
        return f"{bits}{ids[v.path]}" if (v.width or 1) == 1 else f"b{bits} {ids[v.path]}"
    for v in vs:
        # the value carried into the range, at the time it was set
        first = tr.raw_at(v.sid, t0, True) if t0 is not None else None
        if first:
            events.setdefault(first[0], []).append(line(v, first[1]))
        for t, val in tr.history(v, t0, t1):
            events.setdefault(t, []).append(line(v, val))
    with open(path, "w") as f:
        f.write(f"$comment written by wave-scope from {tr.meta['trace']} $end\n")
        f.write(f"$timescale {tr.factor}{tr.unit} $end\n")
        stack: list[str] = []
        for v in vs:
            scope = v.path.rpartition(".")[0].split(".") if "." in v.path else []
            k = 0
            while k < min(len(stack), len(scope)) and stack[k] == scope[k]:
                k += 1
            while len(stack) > k:
                f.write("$upscope $end\n")
                stack.pop()
            for s in scope[k:]:
                f.write(f"$scope module {s} $end\n")
                stack.append(s)
            kind = "real" if v.width is None and v.kind == "real" else "wire"
            size = v.width or 1
            rng_ = f" [{size - 1}:0]" if size > 1 else ""
            f.write(f"$var {kind} {size} {ids[v.path]} {v.path.rpartition('.')[2]}{rng_} $end\n")
        for _ in stack:
            f.write("$upscope $end\n")
        f.write("$enddefinitions $end\n")
        for t in sorted(events):
            f.write(f"#{t}\n" + "\n".join(events[t]) + "\n")
    return sum(len(e) for e in events.values())


def to_gtkw(tr: Trace, cols: list[tuple[str, Var]], at: str | None, path: str) -> None:
    """A GTKWave save file: the trace, the signals, and a marker at a place."""
    marker = -1
    if at:
        p = tr.parse_at(at)
        marker = (tr.edges[p.cycle] if p.cycle is not None else p.tick) * tr.factor
    with open(path, "w") as f:
        f.write("[*] written by wave-scope\n")
        f.write(f'[dumpfile] "{tr.meta["trace"]}"\n')
        f.write(f"*-20.000000 {marker} -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 -1 "
                "-1 -1 -1 -1 -1 -1 -1\n")
        if tr.clock:
            f.write(f"@28\n{tr.clock}\n")
        for _, v in cols:
            if v.path == tr.clock:
                continue
            w = v.width or 1
            name = v.path + (f"[{w - 1}:0]" if w > 1 else "")  # a select shows whole
            f.write(("@28\n" if w == 1 else "@22\n") + name + "\n")


def export(tr: Trace, names: list[str], rng: str | None, csv_path: str | None,
           vcd_path: str | None, gtkw_path: str | None, at: str | None) -> Result:
    if not (csv_path or vcd_path or gtkw_path):
        raise QueryError("export needs --csv FILE, --vcd FILE or --gtkw FILE")
    cols = _columns(tr, names)
    r = Result()
    if csv_path:
        n = to_csv(tr, cols, rng, csv_path)
        r.lines.append(f"wrote {csv_path}: {n} cycles of {len(cols)} signals")
        r.records.append({"csv": os.path.abspath(csv_path), "rows": n})
    if vcd_path:
        n = to_vcd(tr, cols, rng, vcd_path)
        r.lines.append(f"wrote {vcd_path}: {n} changes")
        r.records.append({"vcd": os.path.abspath(vcd_path), "changes": n})
    if gtkw_path:
        to_gtkw(tr, cols, at, gtkw_path)
        r.lines.append(f"wrote {gtkw_path}: open with `gtkwave {gtkw_path}`")
        r.records.append({"gtkw": os.path.abspath(gtkw_path)})
    return r
