"""The trace joined with the elaborated design (slang-scope's index): why, why-not, unmatched.

slang-scope stores every assignment of the design with the if / case / loop conditions
around it, each as a tree a program can evaluate. With the trace's values at a cycle, that
says which assignment drove a signal and which branch was taken: `why`. A register's value
at @N was loaded by the edge that starts the cycle it first shows in, from the values of
the cycle before; a combinational value comes from the same cycle.
"""

from __future__ import annotations

import json
import os

from .query import Result
from .trace import Point, QueryError, Trace, Var
from .values import Value, fmt

TRANSPARENT = ("port", "blackbox")


def _slang():
    try:
        import slang_scope  # noqa: F401
        from slang_scope import Design
        from slang_scope.exprtree import Bits, case_item, evaluate
        from slang_scope.trace import Edge
    except ImportError as e:
        raise QueryError("why, why-not and unmatched need slang-scope: "
                         "pip install 'wave-scope[design]'") from e
    return Design, evaluate, case_item, Bits, Edge


class Joined:
    """A trace and a design, with the names of one mapped to the other."""

    def __init__(self, tr: Trace, design_db: str | None):
        Design, self._evaluate, self._case_item, self._Bits, self._Edge = _slang()
        path = design_db or tr.meta.get("design") or None
        if path and not os.path.exists(path):
            raise QueryError(f"no slang-scope index at {path}")
        try:
            self.d = Design.open(path)
        except Exception as e:
            raise QueryError("no slang-scope index (`slang-scope build ...`, then "
                             f"`wave-scope rebuild --design PATH` or --design): {e}") from e
        self.tr = tr
        self.tracer = self.d.tracer()
        self.maps = self._match()
        if not self.maps:
            raise QueryError("no design instance matches a scope of the trace")
        self._val_cache: dict = {}

    # ---- names -------------------------------------------------------------------------

    def _match(self) -> list[tuple[str, str]]:
        """(design top path, trace scope) for each top: the scope of the trace that holds
        the most of the top's signals by name (TOP.top for Verilator, tb.dut for Icarus)."""
        scopes: dict[str, set[str]] = {}
        for path, in self.tr.con.execute("SELECT path FROM var"):
            sc, _, name = path.rpartition(".")
            scopes.setdefault(sc, set()).add(name)
        out = []
        for top in self.d.tops:
            names = {s.name for s in top.signals} | {p.name for p in top.ports}
            best, score = None, 0
            for sc, have in scopes.items():
                n = len(names & have)
                if n > score or (n == score and best and len(sc) > len(best)):
                    best, score = sc, n
            if best and score:
                out.append((top.path, best))
        return out

    def to_trace(self, dpath: str) -> str | None:
        for top, sc in self.maps:
            if dpath == top or dpath.startswith(top + ".") or dpath.startswith(top + "["):
                return sc + dpath[len(top):]
        return None

    def to_design(self, tpath: str) -> str | None:
        for top, sc in self.maps:
            if tpath.startswith(sc + "."):
                return top + tpath[len(sc):]
        return None

    def trace_var(self, dpath: str) -> Var | None:
        tp = self.to_trace(dpath)
        if tp is None:
            return None
        hit = self.tr._vars("path=?", (tp,))
        return hit[0] if hit else None

    def signal_of(self, name: str):
        """The design signal for a trace name (or a design path), and the trace's Var."""
        try:
            v = self.tr.one(name)
        except QueryError:
            v = None
        if v is not None:
            dp = self.to_design(v.path)
            for alias in ([] if dp else self.tr.aliases(v)):  # the port's net, in the design
                dp = self.to_design(alias)
                if dp:
                    v = self.tr._vars("path=?", (alias,))[0]
                    break
            if dp is None:
                raise QueryError(f"{v.path} is outside the design's scope in the trace "
                                 f"({', '.join(sc for _, sc in self.maps)})")
        else:
            dp = name
        try:
            sig = self.d.signal(dp)
        except Exception as e:
            raise QueryError(f"{dp}: not in the design ({e})") from e
        if v is None:
            v = self.trace_var(sig.path)
            if v is None:
                raise QueryError(f"{sig.path}: in the design, not in the trace")
        return sig, v

    # ---- values ------------------------------------------------------------------------

    def value(self, dpath: str, cycle: int) -> Value | None:
        key = (dpath, cycle)
        if key not in self._val_cache:
            v = self.trace_var(dpath)
            self._val_cache[key] = None if v is None or cycle < 0 else \
                self.tr.at(v, Point(cycle=cycle))
        return self._val_cache[key]

    def ref_value(self, inst, cycle: int):
        """The function exprtree's evaluator calls for a signal ref, at a cycle."""
        def get(ref):
            sym_id, fkind, fa, fb = ref
            node = self.tracer.piece(inst, (sym_id, fkind, fa, fb, None, None),
                                     self._Edge("x", None, None))
            if node is None:
                return None
            val = self.value(node.path, cycle)
            if val is None or isinstance(val, float):
                return None
            return val
        return get

    def fmt_val(self, dpath: str, val: Value | None, radix: str) -> str:
        v = self.trace_var(dpath)
        if v is None:
            return fmt(val, None, radix)
        return self.tr.fmt(v, val, radix)

    # ---- conditions --------------------------------------------------------------------

    def conditions(self, flow_id: int | None, inst, cycle: int) -> tuple[bool | None, list]:
        """Whether the conditions around an assignment held at a cycle (None: unknown),
        and each level: (text, holds, why)."""
        if flow_id is None:
            return True, []
        row = self.d.ix.one("SELECT ctx_id FROM flow WHERE id=?", (flow_id,))
        cid = row[0] if row else None
        levels = []
        ok: bool | None = True
        get = self.ref_value(inst, cycle)
        while cid is not None:
            kind, text, expr, parent = self.d.ix.one(
                "SELECT kind, text, expr, parent FROM ctx WHERE id=?", (cid,))
            if kind == "if":
                held = self._truth(expr, get)
                levels.append((f"if ({text})", held))
            elif kind == "else":
                ptext, pexpr, pparent = self.d.ix.one(
                    "SELECT text, expr, parent FROM ctx WHERE id=?", (parent,))
                t = self._truth(pexpr, get)
                held = None if t is None else not t
                levels.append((f"else of if ({ptext})", held))
                parent = pparent
            elif kind in ("item", "arm", "default", "arm_default"):
                ptext, pexpr, pparent = self.d.ix.one(
                    "SELECT text, expr, parent FROM ctx WHERE id=?", (parent,))
                taken = self._case(pexpr, get)
                want = -1 if kind in ("default", "arm_default") else \
                    json.loads(expr)["item"] if expr else None
                held = None if taken is None or want is None else taken == want
                label = "default" if want == -1 else (text or f"item {want}")
                levels.append((f"case ({ptext}) {label}", held))
                parent = pparent
            elif kind == "case":
                pass  # the selector level: its items say which branch
            else:  # a loop: the iteration is not known from the trace
                levels.append((f"{kind} ({text})", None))
            if levels and levels[-1][1] is False:
                ok = False
            elif levels and levels[-1][1] is None and ok is not False:
                ok = None
            cid = parent
        levels.reverse()
        return ok, levels

    def _truth(self, expr: str | None, get) -> bool | None:
        if not expr:
            return None
        try:
            b = self._evaluate(json.loads(expr), get)
        except Exception:
            return None
        s = str(b)
        if "1" in s:
            return True
        if set(s) <= {"0"}:
            return False
        return None

    def _case(self, expr: str | None, get) -> int | None:
        if not expr:
            return None
        try:
            return self._case_item(json.loads(expr), get)
        except Exception:
            return None


# ---- commands ---------------------------------------------------------------------------

def _short(path: str | None) -> str:
    """A source file relative to the working directory when it is below it."""
    if not path:
        return "?"
    rel = os.path.relpath(path)
    return path if rel.startswith("..") else rel


def _since(tr: Trace, v: Var, n: int) -> int | None:
    set_at, _ = tr.since(v, Point(cycle=n))
    return tr.cycle_of(set_at) if set_at is not None else None


def _driver_lines(j: Joined, sig, n: int, radix: str, indent: str, depth: int,
                  seen: set, out: list, records: list, why_not: str | None = None) -> None:
    """The drivers of a signal at cycle n, the active one first, its inputs below it."""
    tr = j.tr
    v = j.trace_var(sig.path)
    steps = sig.drivers()
    if not steps:
        out.append(f"{indent}(no driver in the design: a primary input, or undriven)")
        return
    rows = []
    for st in steps:
        inst = st.instance._i if st.instance is not None else None
        if st.kind in TRANSPARENT:
            rows.append((True, st, n, []))
            continue
        at = n
        if st.registered:
            # why: the edge that loaded the value; why-not: the edge that could have
            # loaded the value wanted at n, so the cycle before n
            s = _since(tr, v, n) if v is not None and why_not is None else None
            at = (s if s is not None and s <= n else n) - 1
        ok, levels = j.conditions(st._e.flow_id, inst, at) if inst is not None else (None, [])
        rows.append((ok, st, at, levels))
    rows.sort(key=lambda r: {True: 0, None: 1, False: 2}[r[0]])
    for ok, st, at, levels in rows:
        where = f"{_short(st.file)}:{st.line}"
        if st.kind in TRANSPARENT:
            far = [s for _, s in st.ends]
            for s in far:
                val = j.value(s.path, n)
                out.append(f"{indent}<- {s.path} = {j.fmt_val(s.path, val, radix)} @{n}  "
                           f"({where} {st.kind}{' ' + st.detail if st.detail else ''})")
                records.append({"signal": s.path, "cycle": n, "kind": st.kind,
                                "file": st.file, "line": st.line})
                if s.path not in seen:
                    seen.add(s.path)
                    _driver_lines(j, s, n, radix, indent + "  ", depth, seen, out, records)
            continue
        mark = {True: "<-", None: "<?", False: "--"}[ok]
        state = {True: "taken", None: "open: a condition is unknown", False: "not taken"}[ok]
        clock = f" {st.clock}" if st.clock else ""
        val_note = ""
        if why_not is not None:
            value = j.d.ix.one("SELECT value FROM flow WHERE id=?", (st._e.flow_id,))
            if value and value[0]:
                val_note = f"  (assigns {value[0]})"
        out.append(f"{indent}{mark} {st.kind}{clock} @{at}, {where}: {st.text}  [{state}]"
                   f"{val_note}")
        rec = {"kind": st.kind, "file": st.file, "line": st.line, "cycle": at,
               "taken": ok, "conditions": [{"text": t, "holds": h} for t, h in levels]}
        records.append(rec)
        for text, held in levels:
            h = {True: "true", False: "false", None: "unknown"}[held]
            out.append(f"{indent}     {text}: {h}")
        if ok is False:
            continue
        data = []
        here = sig.path.rpartition(".")[0] + "."
        for s in st.data:
            val = j.value(s.path, at)
            short = s.path[len(here):] if s.path.startswith(here) else s.path
            data.append(f"{short} = {j.fmt_val(s.path, val, radix)}")
        ctrl = []
        for s in {s.path: s for s in st.control}.values():
            val = j.value(s.path, at)
            ctrl.append(f"{s.path.rpartition('.')[2]} = {j.fmt_val(s.path, val, radix)}")
        if data:
            out.append(f"{indent}     reads @{at}: " + ", ".join(data))
        if ctrl:
            out.append(f"{indent}     conditions read @{at}: " + ", ".join(ctrl))
        rec["reads"] = {s.path: j.value(s.path, at) for s in st.data}
        if depth > 1 and ok:
            for s in st.data:
                if s.path in seen or s.path == sig.path:
                    continue
                seen.add(s.path)
                val = j.value(s.path, at)
                out.append(f"{indent}     {s.path} = {j.fmt_val(s.path, val, radix)} @{at}")
                _driver_lines(j, s, at, radix, indent + "       ", depth - 1, seen, out,
                              records)


def why(tr: Trace, name: str, at: str, depth: int, radix: str, design_db: str | None,
        not_value: str | None = None) -> Result:
    if not tr.clock:
        raise QueryError("why counts cycles; the index has no clock")
    j = Joined(tr, design_db)
    sig, v = j.signal_of(name)
    p = tr.parse_at(at)
    n = p.cycle if p.cycle is not None else tr.cycle_of(p.tick)
    if n is None:
        raise QueryError(f"{at}: before the first cycle")
    cur = tr.at(v, Point(cycle=n))
    s = _since(tr, v, n)
    _, before = tr.since(v, Point(cycle=n))
    r = Result()
    head = f"{sig.path} = {tr.fmt(v, cur, radix)} @{n}"
    tail = []
    if s is not None:
        tail.append(f"since @{s}")
    if before is not None:
        tail.append(f"before {tr.fmt(v, before, radix)}")
    if not_value is not None:
        r.lines.append(f"why not {sig.path} == {not_value} @{n}: it is "
                       f"{tr.fmt(v, cur, radix)}" + (f" ({'; '.join(tail)})" if tail else ""))
    else:
        r.lines.append(head + (f" ({'; '.join(tail)})" if tail else ""))
    records: list = []
    _driver_lines(j, sig, n, radix, "  ", depth, {sig.path}, r.lines, records, not_value)
    r.records.append({"signal": sig.path, "trace": v.path, "cycle": n, "value": cur,
                      "since": s, "drivers": records})
    if not_value is not None:
        r.lines.append("(`--` not taken: the false condition is the reason; an assignment "
                       f"that gives {not_value} names it in `assigns`)")
    return r


def unmatched(tr: Trace, design_db: str | None, limit: int) -> Result:
    j = Joined(tr, design_db)
    r = Result()
    design_only = []
    seen_trace = set()
    for top in j.d.tops:
        for inst in top.walk():
            for s in list(inst.ports) + list(inst.signals):
                v = j.trace_var(s.path)
                if v is None:
                    design_only.append(s.path)
                else:
                    seen_trace.add(v.path)
    trace_only = []
    for _, sc in j.maps:
        for v in tr._vars("path LIKE ?", (sc + ".%",)):
            if v.path not in seen_trace and v.kind != "parameter":
                trace_only.append(v.path)
    design_only = sorted(set(design_only))
    trace_only = sorted(set(trace_only))
    maps = ", ".join(f"{a} = {b}" for a, b in j.maps)
    r.lines.append(f"design {maps} in the trace; {len(seen_trace)} signals matched, "
                   f"{len(design_only)} only in the design, {len(trace_only)} only in the trace")
    for title, items in (("only in the design", design_only), ("only in the trace", trace_only)):
        if items:
            r.lines.append(f"{title}:")
            for p in items[:limit or None]:
                r.lines.append(f"  {p}")
            if limit and len(items) > limit:
                r.lines.append(f"  ... {len(items) - limit} more (--limit 0 shows all)")
    r.records.append({"maps": j.maps, "matched": len(seen_trace),
                      "design_only": design_only, "trace_only": trace_only})
    return r
