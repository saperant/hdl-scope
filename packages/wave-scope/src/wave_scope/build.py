"""Reading a VCD or FST trace into the index."""

from __future__ import annotations

import os
import re
import time

import pywellen

from . import db
from .values import encode

BATCH = 200_000
RESET_NAME = re.compile(r"(^|_)(rst|reset|areset|aresetn|srst|arst|por)(_?n|_ni|_b|_l|_i|_in)?$",
                        re.IGNORECASE)
CLOCK_NAME = re.compile(r"(^|_)(clk|clock|aclk|ck)(_?\d*|_i|_in)?$", re.IGNORECASE)


class BuildError(Exception):
    pass


def _sid(ref: object) -> int:
    m = re.search(r"\d+", str(ref))
    if not m:
        raise BuildError(f"unexpected signal reference {ref!r} from the trace reader")
    return int(m.group())


def _unit(ts: object) -> tuple[int, str]:
    factor = int(getattr(ts, "factor", 1) or 1)
    unit = str(getattr(ts, "unit", "") or "").strip().lower()
    unit = unit.split(".")[-1]
    unit = {"seconds": "s", "milliseconds": "ms", "microseconds": "us", "nanoseconds": "ns",
            "picoseconds": "ps", "femtoseconds": "fs", "zeptoseconds": "zs",
            "attoseconds": "as"}.get(unit, unit)
    return factor, unit or "ticks"


def _enum_rows(sid: int, v) -> list[tuple[int, int, str]]:
    """(sid, value, label) for a variable with an enum type in the trace."""
    try:
        et = v.enum_type
    except Exception:  # an older reader without enum support
        return []
    if not et:
        return []
    out = []
    for bits, label in et[1]:
        try:
            out.append((sid, int(bits, 2), label))
        except ValueError:  # a label for a value with x or z bits
            continue
    return out


def build(trace: str, out: str, clock: str | None = None, reset: str | None = None) -> dict:
    """Index a trace; returns what the build found, for the summary line."""
    if not os.path.exists(trace):
        raise BuildError(f"no trace at {trace}")
    start = time.monotonic()
    try:
        w = pywellen.Waveform(trace)
    except Exception as e:  # the reader's own message names the problem
        raise BuildError(f"cannot read {trace}: {e}") from e

    con = db.create(out)
    vars_ = list(w.all_vars())
    widths: dict[int, int | None] = {}
    rows = []
    enums = []
    seen: set[str] = set()
    for v in vars_:
        path = v.full_name
        if path in seen:  # the same name dumped twice: keep the first
            continue
        seen.add(path)
        sid = _sid(v.signal_ref)
        width = None if (v.is_real or v.is_string) else v.bitwidth
        widths.setdefault(sid, width)
        enums.extend(_enum_rows(sid, v))
        scope, _, name = path.rpartition(".")
        rows.append((path, name, scope, width, str(v.var_type).lower(),
                     str(v.direction).lower(), sid))
    con.executemany("INSERT INTO var(path, name, scope, width, kind, direction, sid) "
                    "VALUES (?,?,?,?,?,?,?)", rows)
    con.executemany("INSERT OR IGNORE INTO enum VALUES (?,?,?)", enums)

    # One representative var per signal; signals in sid order, each one's changes in time
    # order, so rows go into the (sid, t) key in order.
    reps = {}
    for v in vars_:
        reps.setdefault(_sid(v.signal_ref), v)

    end = 0
    count = 0
    batch: list[tuple[int, int, str]] = []
    insert = "INSERT INTO chg VALUES (?,?,?)"
    for sid in sorted(reps):
        width = widths.get(sid)
        prev_t, prev_v, last = None, None, None
        for t, value in reps[sid].signal:
            if type(value) is int:
                enc = format(value, "x")
            else:
                enc = encode(value, width)
            if t != prev_t and prev_t is not None and prev_v != last:
                batch.append((sid, prev_t, prev_v))
                last = prev_v
            prev_t, prev_v = t, enc  # of several changes at one time the last counts
        if prev_t is not None:
            if prev_v != last:
                batch.append((sid, prev_t, prev_v))
            end = max(end, prev_t)
        if len(batch) >= BATCH:
            con.executemany(insert, batch)
            count += len(batch)
            batch.clear()
    con.executemany(insert, batch)
    count += len(batch)

    factor, unit = _unit(w.timescale)
    clk_path, clocks = _pick_clock(con, clock)
    n_edges = 0
    if clk_path:
        sid = con.execute("SELECT sid FROM var WHERE path=?", (clk_path,)).fetchone()[0]
        n_edges = _write_edges(con, sid)
    rst = _pick_reset(con, reset)

    st = os.stat(trace)
    meta = {
        "schema": db.SCHEMA_VERSION, "trace": os.path.abspath(trace),
        "trace_mtime": repr(st.st_mtime), "trace_size": str(st.st_size),
        "format": str(w.file_format), "factor": str(factor), "unit": unit,
        "end": str(end), "clock": clk_path or "", "clock_arg": clock or "",
        "clocks": " ".join(clocks), "built": time.strftime("%Y-%m-%d %H:%M:%S"),
        "reset": rst[0] if rst else "", "reset_active": str(rst[1]) if rst else "",
        "reset_end": str(rst[2]) if rst else "", "reset_arg": reset or "",
    }
    con.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    db.finish(con, out)
    return {"vars": len(rows), "signals": len(reps), "changes": count, "clock": clk_path,
            "reset": rst[0] if rst else None,
            "clocks": clocks, "cycles": n_edges, "seconds": time.monotonic() - start,
            "unit": unit, "factor": factor, "end": end, "out": out}


def _clock_like(con, sid: int, limit: int = 64) -> tuple[int, int] | None:
    """(rising edges, period) when a 1-bit signal toggles regularly, else None."""
    rows = con.execute("SELECT t, v FROM chg WHERE sid=? ORDER BY t LIMIT ?",
                       (sid, limit)).fetchall()
    rises = [t for (t, v), (_, pv) in zip(rows[1:], rows, strict=False)
             if v == "1" and pv == "0"]
    if len(rises) < 4:
        return None
    periods = {b - a for a, b in zip(rises, rises[1:], strict=False)}
    if len(periods) > 2:  # a gated or a data signal, not a free-running clock
        return None
    total = con.execute("SELECT count(*) FROM chg WHERE sid=? AND v='1'", (sid,)).fetchone()[0]
    return total, min(periods)


def _pick_clock(con, clock: str | None) -> tuple[str | None, list[str]]:
    """The clock that defines cycles, and every signal that looks like a clock."""
    cands = []
    for path, name, sid in con.execute(
            "SELECT path, name, sid FROM var WHERE width=1 ORDER BY length(path), path"):
        if clock is None and not CLOCK_NAME.search(name):
            continue
        cl = _clock_like(con, sid)
        if cl:
            cands.append((path, sid, *cl))
    distinct: dict[int, tuple] = {}
    for c in cands:  # the same signal under several names: the shortest path stands for it
        distinct.setdefault(c[1], c)
    clocks = [c[0] for c in distinct.values()]
    if clock is not None:
        hit = con.execute("SELECT path FROM var WHERE path=? OR name=? ORDER BY length(path)",
                          (clock, clock)).fetchall()
        if not hit:
            raise BuildError(f"--clock {clock}: no such signal in the trace")
        return hit[0][0], clocks
    if not distinct:
        return None, []
    # The most edges wins: the fastest clock, the one most signals are on in a simple design.
    best = max(distinct.values(), key=lambda c: (c[2], -len(c[0])))
    return best[0], clocks


def _write_edges(con, sid: int) -> int:
    prev = None
    edges = []
    for t, v in con.execute("SELECT t, v FROM chg WHERE sid=? ORDER BY t", (sid,)):
        if v == "1" and prev == "0":
            edges.append((len(edges), t))
        prev = v
    con.executemany("INSERT INTO edge VALUES (?,?)", edges)
    return len(edges)


def _reset_shape(con, sid: int) -> tuple[int, int] | None:
    """(active level, the time it is first released) for a 1-bit signal that starts
    asserted and is released early, else None."""
    rows = con.execute("SELECT t, v FROM chg WHERE sid=? ORDER BY t LIMIT 8", (sid,)).fetchall()
    known = [(t, v) for t, v in rows if v in ("0", "1")]
    if len(known) < 2 or len(rows) > 6:
        return None
    level = known[0][1]
    for t, v in known[1:]:
        if v != level:
            return int(level), t
    return None


def _pick_reset(con, reset: str | None) -> tuple[str, int, int] | None:
    """(path, active level, release time) of the reset: the one named, or one inferred by
    name and shape (asserted from the start, released once or a few times)."""
    if reset is not None:
        hit = con.execute("SELECT path, sid, width FROM var WHERE path=? OR name=? "
                          "ORDER BY length(path)", (reset, reset)).fetchall()
        if not hit:
            raise BuildError(f"--reset {reset}: no such signal in the trace")
        if hit[0][2] != 1:
            raise BuildError(f"--reset {reset}: a reset is one bit")
        shape = _reset_shape(con, hit[0][1])
        if shape is None:
            raise BuildError(f"--reset {reset}: it is never released (no change from its "
                             "first known value)")
        return hit[0][0], *shape
    for path, name, sid in con.execute(
            "SELECT path, name, sid FROM var WHERE width=1 ORDER BY length(path), path"):
        if RESET_NAME.search(name):
            shape = _reset_shape(con, sid)
            if shape:
                return path, *shape
    return None
