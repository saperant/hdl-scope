"""Reading a VCD or FST trace into the index."""

from __future__ import annotations

import fnmatch
import os
import re
import time

import pywellen

from . import db
from .values import encode

BATCH = 200_000
RESET_NAME = re.compile(r"(^|_)(rst|reset|areset|aresetn|srst|arst|por)(_?n|_ni|_b|_l|_i|_in)?$",
                        re.IGNORECASE)
CLOCK_NAME = re.compile(r"(clk|clock|(^|_)ck)(_?\d*|_i|_in)?$", re.IGNORECASE)


class BuildError(db.Error):
    """A trace that cannot be indexed: missing, unreadable, incomplete, or a bad option."""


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


def _time_arg(text: str, factor: int, unit: str) -> int:
    """A time such as 120us, as the trace's ticks."""
    from fractions import Fraction

    from .trace import AT, UNITS
    m = AT.match(text.strip())
    if not m or not m.group(2) or m.group(2).lower() not in UNITS or unit not in UNITS:
        raise BuildError(f"{text}: a time with a unit, e.g. 120us")
    t = Fraction(m.group(1)) * Fraction(10) ** (UNITS[m.group(2).lower()] - UNITS[unit]) / factor
    return int(t)


def _keep(path: str, name: str, scopes: list[str]) -> bool:
    """Whether --scope keeps a variable: under one of the scopes, or a clock or a reset."""
    if not scopes or CLOCK_NAME.search(name) or RESET_NAME.search(name):
        return True
    for sc in scopes:
        pat = sc if any(c in sc for c in "*?") else f"*{sc}"
        if fnmatch.fnmatchcase(path, pat + ".*") or fnmatch.fnmatchcase(path.rpartition(".")[0],
                                                                         pat):
            return True
    return False


def build(trace: str, out: str, clock: str | None = None, reset: str | None = None,
          edge: str = "pos", scopes: list[str] | None = None, start_at: str | None = None,
          stop_at: str | None = None, design: str | None = None) -> dict:
    """Index a trace; returns what the build found, for the summary line.

    The index is written to a temporary file and moved into place when complete, so a
    failed build leaves the old index (and no temporary file), and builds at once are safe.
    """
    pending: list = []
    try:
        return _build(pending, trace, out, clock, reset, edge, scopes, start_at, stop_at,
                      design)
    except (KeyboardInterrupt, SystemExit):
        for con, tmp in pending:
            db.abandon(con, tmp)
        raise
    except db.Error:
        for con, tmp in pending:
            db.abandon(con, tmp)
        raise
    except BaseException as e:  # the reader's own errors, a Rust panic included
        for con, tmp in pending:
            db.abandon(con, tmp)
        raise BuildError(f"cannot read {trace}: {type(e).__name__}: {e} (an incomplete "
                         "trace? the simulator may still be writing it)") from e


def _build(pending: list, trace: str, out: str, clock: str | None, reset: str | None,
           edge: str, scopes: list[str] | None, start_at: str | None, stop_at: str | None,
           design: str | None) -> dict:
    """build's work; the connection and temporary file go into pending for clean-up.

    scopes: index only the signals under these scopes (clocks and resets always).
    start_at, stop_at: index only this window of time (the value at its start kept).
    """
    if not os.path.exists(trace):
        raise BuildError(f"no trace at {trace}")
    start = time.monotonic()
    w = pywellen.Waveform(trace)

    factor, unit = _unit(w.timescale)
    t_from = _time_arg(start_at, factor, unit) if start_at else None
    t_to = _time_arg(stop_at, factor, unit) if stop_at else None
    con, tmp = db.create(out)
    pending.append((con, tmp))
    vars_ = [v for v in w.all_vars()
             if _keep(v.full_name, v.full_name.rpartition(".")[2], scopes or [])]
    if not vars_:
        raise BuildError(f"--scope {' '.join(scopes or [])}: no signal there")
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
            if t_to is not None and t > t_to:
                break
            if t_from is not None and t < t_from:  # only the last value before the window
                prev_t, last = t, None
                prev_v = format(value, "x") if type(value) is int else encode(value, width)
                continue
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

    clk_path, clocks = _pick_clock(con, clock)
    if edge not in ("pos", "neg"):
        raise BuildError(f"--edge {edge}: pos or neg")
    n_edges = _write_clocks(con, clk_path, edge == "neg", clocks)
    rst = _pick_reset(con, reset)

    st = os.stat(trace)
    meta = {
        "schema": db.SCHEMA_VERSION, "trace": os.path.abspath(trace),
        "trace_mtime": repr(st.st_mtime), "trace_size": str(st.st_size),
        "format": str(w.file_format), "factor": str(factor), "unit": unit,
        "end": str(end), "clock": clk_path or "", "clock_arg": clock or "",
        "clocks": " ".join(clocks), "edge": edge, "built": time.strftime("%Y-%m-%d %H:%M:%S"),
        "reset": rst[0] if rst else "", "reset_active": str(rst[1]) if rst else "",
        "reset_end": str(rst[2]) if rst else "", "reset_arg": reset or "",
        "scopes": " ".join(scopes or []), "from": start_at or "", "to": stop_at or "",
        "design": design or "",
    }
    con.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    db.finish(con, tmp, out)
    pending.clear()
    return {"vars": len(rows), "signals": len(reps), "changes": count, "clock": clk_path,
            "reset": rst[0] if rst else None,
            "clocks": clocks, "cycles": n_edges, "seconds": time.monotonic() - start,
            "unit": unit, "factor": factor, "end": end, "out": out}


def _clock_like(con, sid: int) -> tuple[int, int] | None:
    """(rising edges, period) when a 1-bit signal is a clock, else None.

    A clock's rising edges are mostly one period apart; the other gaps are whole multiples
    of it (a gated clock, or one stopped for a while). A data signal has no such period.
    """
    prev = None
    rises = []
    for t, v in con.execute("SELECT t, v FROM chg WHERE sid=? ORDER BY t", (sid,)):
        if v == "1" and prev == "0":
            rises.append(t)
        prev = v
    if len(rises) < 4:
        return None
    gaps = [b - a for a, b in zip(rises, rises[1:], strict=False)]
    counts: dict[int, int] = {}
    for g in gaps:
        counts[g] = counts.get(g, 0) + 1
    period = min(g for g, n in counts.items() if n == max(counts.values()))
    regular = sum(n for g, n in counts.items() if g == period)
    if regular * 2 < len(gaps) or any(g % period for g in gaps):
        return None
    return len(rises), period


def _pick_clock(con, clock: str | None) -> tuple[str | None, list[str]]:
    """The clock that defines cycles, and every signal that looks like a clock."""
    def scan(by_name: bool) -> dict[int, tuple]:
        distinct: dict[int, tuple] = {}
        for path, name, sid in con.execute(
                "SELECT path, name, sid FROM var WHERE width=1 ORDER BY length(path), path"):
            if by_name and not CLOCK_NAME.search(name):
                continue
            if sid in distinct:  # the same signal under several names: the shortest path
                continue
            cl = _clock_like(con, sid)
            if cl:
                distinct[sid] = (path, sid, *cl)
        return distinct
    distinct = scan(True)
    if not distinct:  # no signal named like a clock: any regular one
        distinct = scan(False)
    clocks = [c[0] for c in distinct.values()]
    if clock is not None:
        hit = con.execute("SELECT path FROM var WHERE path=? OR name=? ORDER BY length(path)",
                          (clock, clock)).fetchall()
        if not hit:
            raise BuildError(f"--clock {clock}: no such signal in the trace")
        if hit[0][0] not in clocks:
            clocks.insert(0, hit[0][0])
        return hit[0][0], clocks
    if not distinct:
        return None, []
    # The most edges wins: the fastest clock, the one most signals are on in a simple design.
    best = max(distinct.values(), key=lambda c: (c[2], -len(c[0])))
    return best[0], clocks


def _write_edges(con, cid: int, sid: int, falling: bool) -> int:
    prev = None
    edges = []
    want, was = ("0", "1") if falling else ("1", "0")
    for t, v in con.execute("SELECT t, v FROM chg WHERE sid=? ORDER BY t", (sid,)):
        if v == want and prev == was:
            edges.append((cid, len(edges), t))
        prev = v
    con.executemany("INSERT INTO edge VALUES (?,?,?)", edges)
    return len(edges)


def _write_clocks(con, primary: str | None, falling: bool, clocks: list[str]) -> int:
    """Edges of every clock, both ways. Clock 0 is the primary one, on the edge asked for."""
    n_edges = 0
    order = ([(primary, falling)] if primary else []) + \
        [(c, f) for c in clocks for f in (False, True) if (c, f) != (primary, falling)]
    for cid, (path, f) in enumerate(order):
        sid = con.execute("SELECT sid FROM var WHERE path=?", (path,)).fetchone()[0]
        con.execute("INSERT INTO clock VALUES (?,?,?)", (cid, path, "neg" if f else "pos"))
        n = _write_edges(con, cid, sid, f)
        if cid == 0 and primary:
            n_edges = n
    return n_edges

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
