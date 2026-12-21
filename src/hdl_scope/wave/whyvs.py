"""why against a passing run: follow a wrong value back to where the two runs first part.

`why SIG @T --vs PASS` starts at the first cycle where SIG differs from the passing run,
not at the failure. At that cycle the runs agree on everything earlier, so the inputs of
the assignment that drove SIG are compared value for value. One that differs is followed
to its own first difference, which is earlier. The walk ends at an assignment whose
inputs are the same in both runs: there the logic, or the branch it took, is where they
part (or an input of the design differs: a stimulus difference).

A late symptom of an early bug (a count that went wrong long before the data did) is
found this way in one call, where a walk from the failure back has to try every input.
"""

from __future__ import annotations

from .design import (
    TRANSPARENT,
    Joined,
    _at,
    _overridden,
    _reads,
    _self_read,
    _short,
    _text_reads,
    _word_of,
)
from .diff import _cycles, _first_diff
from .query import Result
from .trace import QueryError, Trace

HOPS = 64


class Runs:
    """The same design path in this run and the passing one."""

    def __init__(self, a: Joined, b: Joined):
        self.a, self.b = a, b
        self.last = min(len(a.tr.edges), len(b.tr.edges)) - 1
        self._first: dict = {}

    def values(self, path: str, cycle: int):
        return self.a.value(path, cycle), self.b.value(path, cycle)

    def first_diff(self, path: str, upto: int) -> int | None:
        """The first cycle up to upto where the path's value differs between the runs."""
        upto = min(upto, self.last)
        key = (path, upto)
        if key in self._first:
            return self._first[key]
        va, vb = self.a.trace_var(path), self.b.trace_var(path)
        got = None
        if va is not None and vb is not None and not va.path.endswith("]"):
            d = _first_diff(_cycles(self.a.tr, va), _cycles(self.b.tr, vb), upto)
            got = d[0] if d else None
        else:  # a memory word, or a part of a signal: cycle by cycle
            for c in range(0, upto + 1):
                x, y = self.values(path, c)
                if x != y:
                    got = c
                    break
        self._first[key] = got
        return got


def _hop(j: Joined, path: str, d: int) -> list[dict]:
    """Every assignment of a path, at the edge (a register: d-1) or cycle (combinational:
    d) that gave its value at d, with whether it was taken in this run and what it reads,
    conditions included. A port is a read of the signal beyond it, at d."""
    word = _word_of(j, path)
    if word is not None:
        base, _ = j.element(word)
        steps = [st for st in base.drivers() if st.registered]
    else:
        sig, _ = j.signal_of(path)
        steps = sig.drivers()
    out = []
    for st in steps:
        if st.kind in TRANSPARENT:
            out.append({"kind": st.kind, "file": st.file, "line": st.line, "cycle": d,
                        "taken": True, "text": st.text or "",
                        "reads": [s.path for _, s in st.ends]})
            continue
        c = d - 1 if st.registered else d
        inst = st.instance._i if st.instance is not None else None
        ok, levels = j.conditions(st._e.flow_id, inst, c) if inst is not None else (None, [])
        if not st.registered:
            ok, levels = _self_read(path, ok, levels)
            if ok and _overridden(j, path, st, j.value(path, c)):
                ok = False
        reads = list(_reads(j, st, c, word or path))
        for _, _, rd in levels:
            reads += [q for q in rd if q not in reads]
        reads += [q for q in _text_reads(j, path, st.text) if q not in reads]
        out.append({"kind": st.kind, "file": st.file, "line": st.line, "cycle": c,
                    "taken": ok, "text": st.text, "reads": reads,
                    "conditions": [{"text": t, "holds": h} for t, h, _ in levels]})
    return out


def why_vs(tr: Trace, other: Trace, name: str, at: str, radix: str,
           design_db: str | None, other_db: str | None) -> Result:
    if not tr.clock or not other.clock:
        raise QueryError("why --vs compares cycles: both runs need a clock")
    a = Joined(tr, design_db)
    b = Joined(other, other_db)
    runs = Runs(a, b)
    p = tr.parse_at(at)
    n = p.cycle if p.cycle is not None else tr.cycle_of(p.tick)
    if n is None:
        raise QueryError(f"{at}: before the first cycle")
    path = _word_of(a, name) or a.signal_of(name)[0].path

    def fmt(q, v):
        return a.fmt_val(q, v, radix)

    r = Result()
    d = runs.first_diff(path, n)
    if d is None:
        x, y = runs.values(path, n)
        r.lines.append(f"{path} = {fmt(path, x)} @{n} in both runs: no difference up to "
                       f"{_at(n)}")
        r.records.append({"signal": path, "first_diff": None, "chain": []})
        return r
    chain = []
    seen = set()
    root = None
    for _ in range(HOPS):
        seen.add(path)
        x, y = runs.values(path, d)
        r.lines.append(f"{path} first differs @{d}: {fmt(path, x)} / {fmt(path, y)} (passing)")
        drivers = _hop(a, path, d)
        step = {"signal": path, "cycle": d, "value": x, "passing": y, "drivers": drivers}
        chain.append(step)
        if not drivers:
            r.lines.append("  (no assignment drives it in the design: an input of the "
                           "design differs, a stimulus difference)")
            root = step
            break
        differ, same = [], {}
        for rec in drivers:
            c = rec["cycle"]
            mark = {True: "<-", None: "<?", False: "--"}[rec["taken"]]
            r.lines.append(f"  {mark} {rec['kind']} {_at(c)}, {_short(rec['file'])}:"
                           f"{rec['line']}: {rec['text']}")
            for q in rec["reads"]:
                if c < 0:
                    continue
                qa, qb = runs.values(q, c)
                if qa == qb:
                    same.setdefault(c, {})[q] = qa
                elif q not in seen and all(q != w for _, w in differ):
                    first = runs.first_diff(q, c)
                    differ.append((first if first is not None else c, q))
                    r.lines.append(f"       {_tail(q, path)} = {fmt(q, qa)} / {fmt(q, qb)} "
                                   f"(passing) {_at(c)}")
        for c, vals in same.items():
            r.lines.append(f"     same in both {_at(c)}: " + ", ".join(
                f"{_tail(q, path)} = {fmt(q, v)}" for q, v in vals.items()))
        if not differ:
            root = step
            taken = [rec for rec in drivers if rec["taken"]] or \
                [rec for rec in drivers if rec["taken"] is None] or drivers
            where = ", ".join(f"{_short(t['file'])}:{t['line']}" for t in taken)
            r.lines.append(f"  every input is the same in both runs: the runs part here, in "
                           f"the logic of {where} (or the branch it took)")
            for t in taken:
                for cond in t.get("conditions") or []:
                    h = {True: "true", False: "false", None: "unknown"}[cond["holds"]]
                    r.lines.append(f"     {_short(t['file'])}:{t['line']} under "
                                   f"{cond['text']}: {h}")
            step["parted"] = [{"file": t["file"], "line": t["line"]} for t in taken]
            break
        d, path = min(differ)
    r.records.append({"signal": chain[0]["signal"], "first_diff": chain[0]["cycle"],
                      "chain": chain, "root": root})
    return r


def _tail(q: str, path: str) -> str:
    here = path.rpartition(".")[0] + "."
    return q[len(here):] if q.startswith(here) else q
