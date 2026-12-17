"""The commands as Python calls, for test frameworks and scripts.

    import wave_scope
    run = wave_scope.open("sim/dump.fst")        # indexes it, or reuses a fresh index
    run.value("u_acc.acc_q", "@12")              # {'signal': ..., 'value': 26, ...}
    run.when("out_valid && !out_ready")          # [{'from': 5, 'to': 5}, ...]
    run.check("req |-> ##[1:4] ack")             # {'attempts': ..., 'failures': [...]}

Every method returns the records `--json` prints. `hint` turns a failure (a time and the
signals a check names) into the wave-scope lines to run, for a failure report.
"""

from __future__ import annotations

import os

from . import db, query
from .build import build
from .trace import Trace


class Run:
    def __init__(self, trace: Trace, index: str):
        self.trace = trace
        self.index = index

    # each returns the records of the command of the same name
    def status(self) -> dict:
        return query.status(self.trace).records[0]

    def signals(self, pattern: str | None = None) -> list[dict]:
        return query.signals(self.trace, pattern, 0).records

    def value(self, name: str, at: str, radix: str = "hex") -> dict:
        return query.value(self.trace, [name], at, radix).records[0]

    def values(self, names: list[str], at: str) -> list[dict]:
        return query.value(self.trace, names, at, "hex").records

    def changes(self, name: str, rng: str | None = None) -> list[dict]:
        return query.changes(self.trace, name, rng, "hex", 0, fold=False).records

    def when(self, cond: str, rng: str | None = None) -> list[dict]:
        return query.when(self.trace, cond, rng, None, 0).records

    def show(self, names: list[str], rng: str | None = None) -> list[dict]:
        return query.show(self.trace, names, rng, "hex", 0, fold=False).records

    def check(self, prop: str, rng: str | None = None) -> dict:
        from .check import check
        return check(self.trace, prop, rng, None, 0).records[0]

    def txn(self, iface: str, rng: str | None = None) -> list[dict]:
        from .txn import txn
        return txn(self.trace, iface, rng, "hex", 0).records

    def xcheck(self, pattern: str | None = None, rng: str | None = None) -> list[dict]:
        return query.xcheck(self.trace, pattern, rng, 0).records

    def cover(self, name: str, rng: str | None = None) -> dict:
        return query.cover(self.trace, name, rng, "hex", 0).records[0]

    def cycle_at(self, time: str) -> int | None:
        """The cycle a time falls in: @125ns -> 12."""
        p = self.trace.parse_at(time)
        if p.cycle is not None:
            return p.cycle
        return self.trace.cycle_of(p.tick)

    def hint(self, time: str, signals: list[str] = ()) -> list[str]:
        """wave-scope lines to start from, for a failure at a time on some signals."""
        n = self.cycle_at(time)
        at = f"@{n}" if n is not None else time
        lead = f"wave-scope --db {self.index}" if self.index != db.DEFAULT_DB else "wave-scope"
        lines = []
        if signals:
            names = " ".join(signals)
            lines.append(f"{lead} value {at} {names}")
            if n is not None:
                lines.append(f"{lead} show @{max(n - 8, 0)}..{n} {names}")
            for s in signals[:3]:
                lines.append(f"{lead} changes {s} @..{n if n is not None else ''}")
        lines.append(f"{lead} xcheck")
        return lines


def open(path: str, clock: str | None = None, reset: str | None = None) -> Run:  # noqa: A001
    """A run from an index (.db) or a trace (indexed into .wave-scope/ beside the working
    directory, reused while the trace is unchanged)."""
    if path.endswith(".db"):
        return Run(Trace.open(path), path)
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    out = os.path.join(".wave-scope", os.path.basename(path).replace(".", "_") + ".db")
    try:
        _, meta = db.read_meta(out)
        st = os.stat(path)
        fresh = (meta.get("schema") == db.SCHEMA_VERSION
                 and meta.get("trace") == os.path.abspath(path)
                 and meta.get("trace_mtime") == repr(st.st_mtime)
                 and meta.get("trace_size") == str(st.st_size)
                 and (clock is None or meta.get("clock_arg") == clock)
                 and (reset is None or meta.get("reset_arg") == reset))
    except (db.IndexError_, OSError):
        fresh = False
    if not fresh:
        build(path, out, clock, reset)
    return Run(Trace.open(out), out)
