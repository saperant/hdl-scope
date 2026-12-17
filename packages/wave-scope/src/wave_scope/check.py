"""Temporal checks over the trace: a small part of SVA's properties.

    property := ['disable iff' '(' cond ')'] (seq ('|->' | '|=>') seq | cond)
    seq      := cond (delay cond)*
    delay    := '##' N | '##[' A ':' B ']' | '##[' A ':$]'

A cond is a condition as `when` takes it ($past, $rose and the rest included). `a |-> b`
starts an attempt at every cycle where the antecedent matches, and the attempt passes when
the consequent matches from the cycle the antecedent ended (`|=>`: the cycle after). A
property without `|->` is an invariant: the condition holds at every cycle. An attempt whose
window runs past the end of the trace without a match is unfinished, not failed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import expr as ex
from .query import Result, _samples
from .trace import Point, QueryError, Trace

DELAY = re.compile(r"##\s*(?:(\d+)|\[\s*(\d+)\s*:\s*(\d+|\$)\s*\])")
SPLIT = re.compile(r"(\|->|\|=>|##\s*\[\s*\d+\s*:\s*(?:\d+|\$)\s*\]|##\s*\d+)")
DISABLE = re.compile(r"^\s*disable\s+iff\s*\(", re.IGNORECASE)


@dataclass
class Seq:
    terms: list  # parsed conditions
    delays: list[tuple[int, int | None]]  # before each term after the first; None: to the end


@dataclass
class Prop:
    text: str
    ante: Seq | None
    cons: Seq
    overlap: bool = True
    disable: object = None


def _seq(parts: list[str], text: str) -> Seq:
    terms, delays = [], []
    expect_term = True
    for p in parts:
        p = p.strip()
        m = DELAY.fullmatch(p)
        if m:
            if expect_term and terms:
                raise QueryError(f"{text}: two delays in a row")
            lo = int(m.group(1) if m.group(1) is not None else m.group(2))
            hi = lo if m.group(1) is not None else (None if m.group(3) == "$" else
                                                     int(m.group(3)))
            if hi is not None and hi < lo:
                raise QueryError(f"{text}: ##[{lo}:{hi}] runs backwards")
            if not terms:  # a leading delay: a true first term
                terms.append(ex.parse("1"))
            delays.append((lo, hi))
            expect_term = True
            continue
        if not p:
            continue
        if not expect_term:
            raise QueryError(f"{text}: a delay (##N) between two conditions")
        terms.append(ex.parse(p))
        expect_term = False
    if expect_term:
        raise QueryError(f"{text}: a sequence ends with a condition, not a delay")
    return Seq(terms, delays)


def parse(text: str) -> Prop:
    rest = text
    disable = None
    m = DISABLE.match(rest)
    if m:
        depth, i = 1, m.end()
        while i < len(rest) and depth:
            depth += {"(": 1, ")": -1}.get(rest[i], 0)
            i += 1
        if depth:
            raise QueryError(f"{text}: disable iff ( has no )")
        disable = ex.parse(rest[m.end():i - 1])
        rest = rest[i:]
    parts = SPLIT.split(rest)
    imp = [i for i, p in enumerate(parts) if p in ("|->", "|=>")]
    if len(imp) > 1:
        raise QueryError(f"{text}: one implication (|-> or |=>) at most")
    if not imp:
        if any(DELAY.fullmatch(p.strip()) for p in parts):
            raise QueryError(f"{text}: a sequence alone is not a check; write `a |-> b ##1 c`")
        return Prop(text, None, _seq(parts, text), True, disable)
    i = imp[0]
    return Prop(text, _seq(parts[:i], text), _seq(parts[i + 1:], text), parts[i] == "|->",
                disable)


def _conds(p: Prop) -> list:
    out = (list(p.ante.terms) if p.ante else []) + list(p.cons.terms)
    return ([p.disable] if p.disable is not None else []) + out


def check(tr: Trace, text: str, rng: str | None, first: int | None, limit: int,
          strict: bool = False, radix: str = "hex") -> Result:
    """strict: an attempt unfinished at the end of the trace fails (a liveness check)."""
    if not tr.clock:
        raise QueryError("check counts cycles; the index has no clock")
    prop = parse(text)
    if rng is None and tr.reset:
        rng = "@reset.."
    conds = _conds(prop)
    vars_ = {}
    for c in conds:
        for v in ex.bind(c, tr):
            vars_[v.shown] = v
    back = max(ex.depth(c) for c in conds)
    t0, t1 = tr.range_ticks(rng)
    c0 = (tr.cycle_of(t0) or 0) if t0 is not None else 0
    c1 = tr.cycle_of(t1) if t1 is not None else len(tr.edges) - 1
    if c1 is None or c1 < c0:
        raise QueryError(f"{rng}: no cycles")
    lo = max(c0 - back, 0)
    points = [tr.sample_tick(Point(cycle=n)) for n in range(lo, c1 + 1)]
    series = {n: _samples(tr, v, points) for n, v in vars_.items()}

    truth_cache: dict[tuple[int, int], int | None] = {}

    def holds(cond, k: int) -> bool:
        key = (id(cond), k)
        if key not in truth_cache:
            def past(name, b, k=k):
                i = k - b - lo
                return series[name][i] if i >= 0 else None
            env = ex.Env({n: s[k - lo] for n, s in series.items()}, past)
            truth_cache[key] = ex.truth(cond, env)
        return truth_cache[key] == 1

    def ends(seq: Seq, start: int) -> tuple[set[int], bool]:
        """Cycles where the sequence, started at start, can end; and whether some path
        ran past the last cycle."""
        if start > c1:
            return set(), True
        if not holds(seq.terms[0], start):
            return set(), False
        cur, over = {start}, False
        for (dlo, dhi), term in zip(seq.delays, seq.terms[1:], strict=True):
            nxt = set()
            for e in cur:
                top = c1 if dhi is None else e + dhi
                if dhi is None or top > c1:  # ##[A:$] may still match after the trace
                    over = True
                for k in range(e + dlo, min(top, c1) + 1):
                    if holds(term, k):
                        nxt.add(k)
            cur = nxt
            if not cur:
                break
        return cur, over

    def disabled(a: int, b: int) -> bool:
        return prop.disable is not None and any(holds(prop.disable, k)
                                                for k in range(a, min(b, c1) + 1))

    attempts = passed = unfinished = vacuous = 0
    fails: list[dict] = []
    for k in range(c0, c1 + 1):
        if prop.ante is None:
            if disabled(k, k):
                continue
            attempts += 1
            if holds(prop.cons.terms[0], k):
                passed += 1
            else:
                fails.append({"at": k, "why": "the condition does not hold"})
            continue
        a_ends, _ = ends(prop.ante, k)
        if not a_ends:
            vacuous += 1
            continue
        for a in sorted(a_ends):
            s = a if prop.overlap else a + 1
            if disabled(k, s):
                continue
            attempts += 1
            c_ends, over = ends(prop.cons, s)
            if c_ends:
                passed += 1
            elif (over or s > c1) and not strict:
                unfinished += 1
            elif over or s > c1:
                fails.append({"at": k, "antecedent_end": a, "consequent_from": s,
                              "why": f"antecedent matched @{k}; the consequent did not "
                                     "match by the end of the trace (--strict)"})
            else:
                span = _span(prop.cons, s, c1)
                fails.append({"at": k, "antecedent_end": a, "consequent_from": s,
                              "window": span,
                              "why": f"antecedent matched @{k}" +
                                     (f"..{a}" if a != k else "") +
                                     f"; the consequent has no match from @{s}" +
                                     (f" (window @{s}..{span})" if span != s else "")})
    r = Result()
    where = f" in {rng}" if rng else ""
    summary = (f"{prop.text.strip()}: {attempts} attempts{where}, {passed} passed, "
               f"{len(fails)} failed")
    if unfinished:
        summary += f", {unfinished} unfinished at the end of the trace"
    r.lines.append(summary)
    # the values the property reads, where each failure looks: the consequent's start
    def values_at(k: int) -> str:
        if not (lo <= k <= c1):
            return ""
        return ", ".join(f"{n.rpartition('.')[2]}={tr.fmt(v, series[n][k - lo], radix, False)}"
                         for n, v in vars_.items())
    for f in fails:
        k = f.get("consequent_from", f["at"])
        f["values_at"] = min(k, c1)
        f["values"] = {n: _jsonv(series[n][min(k, c1) - lo]) for n in vars_}
    # consecutive failures of one kind are one line: a stuck handshake is one finding
    groups: list[list[dict]] = []
    for f in fails:
        g = groups[-1] if groups else None
        if g and f["at"] == g[-1]["at"] + 1 and \
                f["why"].split(";")[-1].split(" from ")[0] == \
                g[-1]["why"].split(";")[-1].split(" from ")[0]:
            g.append(f)
        else:
            groups.append([f])
    cap = first if first is not None else limit
    for g in groups[:cap or None]:
        f = g[0]
        span = f"@{f['at']}" + (f"..{g[-1]['at']} ({len(g)} attempts)" if len(g) > 1 else "")
        vals = values_at(f["values_at"])
        r.lines.append(f"  failed {span}: {f['why']}" +
                       (f"\n      @{f['values_at']}: {vals}" if vals else ""))
    if cap and len(groups) > cap and first is None:
        r.lines.append(f"  ... {len(groups) - cap} more runs of failures (--limit 0 shows all)")
    r.records.append({"property": prop.text.strip(), "attempts": attempts, "passed": passed,
                      "failed": len(fails), "unfinished": unfinished,
                      "failures": fails[:cap or None]})
    r.findings = len(fails)
    return r


def _jsonv(v):
    from .values import is_known
    return v if v is None or is_known(v) else str(v)


def _span(seq: Seq, start: int, last: int) -> int:
    """The last cycle the sequence could reach from start: where its window ends."""
    e = start
    for _, hi in seq.delays:
        if hi is None:
            return last
        e += hi
    return min(e, last)
