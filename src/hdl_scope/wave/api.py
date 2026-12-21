"""The commands as Python calls, for test frameworks and scripts.

    import hdl_scope.wave as wave_scope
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
from .build import BuildError, build
from .trace import QueryError, Trace


class Run:
    def __init__(self, trace: Trace, index: str):
        self.trace = trace
        self.index = index

    # each returns the records of the command of the same name (what --json prints)
    def status(self) -> dict:
        """The trace, its clock(s), reset and size."""
        return query.status(self.trace).records[0]

    def signals(self, pattern: str | None = None) -> list[dict]:
        """The signals whose path matches a wildcard (all, without one)."""
        return query.signals(self.trace, pattern, 0).records

    def value(self, name: str, at: str, radix: str = "hex") -> dict:
        """A signal at @CYCLE or @TIME: value, since when, what it was before."""
        return query.value(self.trace, [name], at, radix).records[0]

    def values(self, names: list[str], at: str) -> list[dict]:
        """Several signals at one point."""
        return query.value(self.trace, names, at, "hex").records

    def changes(self, name: str, rng: str | None = None) -> list[dict]:
        """Every change of a signal in a range (@A..B; default the whole run)."""
        return query.changes(self.trace, name, rng, "hex", 0, fold=False).records

    def when(self, cond: str, rng: str | None = None) -> list[dict]:
        """The cycles an expression holds, as runs {'from', 'to'}."""
        return query.when(self.trace, cond, rng, None, 0).records

    def show(self, names: list[str], rng: str | None = None) -> list[dict]:
        """A row per cycle with the signals' values."""
        return query.show(self.trace, names, rng, "hex", 0, fold=False).records

    def check(self, prop: str, rng: str | None = None, strict: bool = False) -> dict:
        """An assertion (SVA subset) over the run: attempts and failures."""
        from .check import check
        return check(self.trace, prop, rng, None, 0, strict).records[0]

    def txn(self, iface: str | None, rng: str | None = None, to: str | None = None,
            expect: str | None = None, valid: str | None = None, ready: str | None = None,
            data: list[str] | None = None) -> list[dict]:
        """The transfers of an interface (None: the interfaces found); with to, the
        latency to another; with expect, mismatches against a file of expected ones."""
        from .txn import txn
        return txn(self.trace, iface, rng, "hex", 0, to, valid, ready, data, expect).records

    def xcheck(self, pattern: str | None = None, rng: str | None = None) -> list[dict]:
        """Signals that are x or z after reset, the earliest first."""
        return query.xcheck(self.trace, pattern, rng, 0).records

    def cover(self, name: str, rng: str | None = None) -> dict:
        """The values a signal took, and the enum labels it never did."""
        return query.cover(self.trace, name, rng, "hex", 0).records[0]

    def diff(self, other: str, names: list[str] = (), first: bool = False) -> list[dict]:
        """Where another run (a trace or an index) first differs, signal by signal."""
        from .diff import diff, open_other
        o = open_other(self.trace, other, self.index)
        return diff(self.trace, o, list(names), first, "hex", 0, ("this", "other")).records

    def why(self, name: str, at: str, depth: int = 1, design: str | None = None,
            all: bool = False) -> dict:  # noqa: A002
        """The assignment that drove a value, its conditions and reads (needs slang-scope)."""
        from .design import why
        return why(self.trace, name, at, depth, "hex", design, show_all=all).records[0]

    def why_not(self, name: str, want: str, at: str, design: str | None = None) -> dict:
        """The assignments that could have given want at a cycle, and why they did not."""
        from .design import why
        return why(self.trace, name, at, 1, "hex", design, want).records[0]

    @property
    def stale(self) -> bool:
        """Whether the trace changed after the index was built."""
        return not db.is_fresh(self.index, self.trace.meta["trace"])

    def cycle_at(self, time: str | int, unit: str | None = None) -> int | None:
        """The cycle a time falls in: @125ns -> 12 (a time on an edge: the cycle the edge
        starts; sampled_cycle gives the one a check at that edge saw)."""
        if not isinstance(time, str):
            time = f"@{time}{unit or ''}"
        p = self.trace.parse_at(time)
        if p.cycle is not None:
            return p.cycle
        return self.trace.cycle_of(p.tick)

    def hint(self, time: str, signals: list[str] = ()) -> list[str]:
        """wave-scope lines to start from, for a failure at a time on some signals: each
        runs as printed (the index named, the signals by their full paths). A time on a
        clock edge is a check at that edge, which sampled the cycle before it."""
        n = self.sampled_cycle(time)
        at = f"@{n}" if n is not None else time
        opt = f" --db {self.index}"
        paths = []
        for s in signals:
            try:
                paths.append(self.trace.one(s).shown)
            except QueryError:
                continue
        lines = []
        if paths:
            names = " ".join(paths)
            lines.append(f"wave-scope value{opt} {at} {names}")
            if n is not None:
                lines.append(f"wave-scope show{opt} @{max(n - 8, 0)}..{n} {names}")
                if self.trace.meta.get("design"):
                    lines.append(f"wave-scope why{opt} {paths[0]} {at}")
            for s in paths[:3]:
                lines.append(f"wave-scope changes{opt} {s} @..{n if n is not None else ''}")
        lines.append(f"wave-scope xcheck{opt}")
        return lines

    def sampled_cycle(self, time: str | int, unit: str | None = None) -> int | None:
        """The cycle a check at a time saw: a time on a rising edge samples the cycle
        before that edge; any other time falls in its own cycle. A number with a unit
        (get_sim_time('ps'), 'ps') is taken too."""
        if not isinstance(time, str):
            time = f"@{time}{unit or ''}"
        p = self.trace.parse_at(time)
        if p.cycle is not None:
            return p.cycle
        e = self.trace.edge_at(p.tick)
        if e is not None:
            return max(e - 1, 0)
        return self.trace.cycle_of(p.tick)


def open(path: str, clock: str | None = None, reset: str | None = None,  # noqa: A001
         index: str | None = None, index_dir: str | None = None,
         design: str | None = None) -> Run:
    """A run from an index (.db) or a trace.

    A trace is indexed once and the index reused while the trace is unchanged. The index
    goes to `index` if given, else into index_dir, $WAVE_SCOPE_CACHE or a .wave-scope folder
    beside the trace, named after the trace and a hash of its path: traces of one name in
    several run folders get their own, and processes opening traces at once are safe. An
    index that `wave-scope build` wrote beside the trace (.wave-scope/trace.db) is used when
    it is fresh. Raises wave_scope.Error (BuildError, QueryError) when it cannot.
    """
    if path.endswith(".db"):
        return Run(Trace.open(path), path)
    if not os.path.exists(path):
        raise BuildError(f"no trace at {path}")
    if index is None and index_dir is None and clock is None and reset is None:
        cli_index = os.path.join(os.path.dirname(os.path.abspath(path)), db.DEFAULT_DB)
        if db.is_fresh(cli_index, path):
            return Run(Trace.open(cli_index), cli_index)
    out = index or db.index_for(path, index_dir)
    fresh = db.is_fresh(out, path)
    if fresh and (clock or reset or design):
        _, meta = db.read_meta(out)
        fresh = ((clock is None or meta.get("clock_arg") == clock)
                 and (reset is None or meta.get("reset_arg") == reset)
                 and (design is None or meta.get("design") == os.path.abspath(design)))
    if not fresh:
        build(path, out, clock, reset, design=os.path.abspath(design) if design else None)
    return Run(Trace.open(out), out)
