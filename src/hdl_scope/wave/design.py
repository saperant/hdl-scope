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
import re

from .query import Result
from .trace import Point, QueryError, Trace, Var
from .values import Value, fmt

TRANSPARENT = ("port", "blackbox")
_ELEMENT = re.compile(r"^(.*?)\.?\[(\d+)\]$")  # a memory word: top.u.mem[2], tb.u.mem.[2]


def _is_vhdl(path: str | None) -> bool:
    """Whether an index is vhdl-scope's (its meta names the GHDL it was built with)."""
    if not path or not os.path.exists(path):
        return False
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return con.execute("SELECT 1 FROM meta WHERE key='ghdl'").fetchone() is not None
        finally:
            con.close()
    except sqlite3.Error:
        return False


def _frontend(vhdl: bool):
    """Design, evaluate, case_item, Bits, Edge of slang-scope; of vhdl-scope only Design and
    Edge (its conditions are text, evaluated here)."""
    if vhdl:
        from hdl_scope.vhdl import Design
        from hdl_scope.vhdl.trace import Edge

        return Design, None, None, None, Edge
    from hdl_scope.sv import Design
    from hdl_scope.sv.exprtree import Bits, case_item, evaluate
    from hdl_scope.sv.trace import Edge

    return Design, evaluate, case_item, Bits, Edge


class Joined:
    """A trace and a design, with the names of one mapped to the other."""

    def __init__(self, tr: Trace, design_db: str | None):
        path = design_db or tr.meta.get("design") or None
        if path is None and os.path.exists(os.path.join(".vhdl-scope", "index.db")) and \
                not os.path.exists(os.path.join(".slang-scope", "index.db")):
            path = os.path.join(".vhdl-scope", "index.db")
        if path and not os.path.exists(path):
            raise QueryError(f"no slang-scope or vhdl-scope index at {path}")
        self.vhdl = _is_vhdl(path)
        Design, self._evaluate, self._case_item, self._Bits, self._Edge = _frontend(self.vhdl)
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
                return re.sub(r"\.\[(\d+)\]", r"[\1]", top + tpath[len(sc):])
        return None

    def trace_var(self, dpath: str) -> Var | None:
        tp = self.to_trace(dpath)
        if tp is None:
            return None
        hit = self.tr._vars("path=?", (tp,))
        if hit:
            return hit[0]
        m = _ELEMENT.match(tp)
        if m:  # a word of a memory: GHW names it mem.[2]
            hit = self.tr._vars("path=?", (f"{m[1]}.[{m[2]}]",))
            if hit:
                return hit[0]
        if tp.endswith("]") and "[" in tp:
            # a part of a signal (tick_q[2:0]): the trace's own select of the whole one
            try:
                return self.tr.one(tp)
            except QueryError:
                return None
        return None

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
            # cycle -1: before the first edge, what the first edge samples (a reset at @0)
            if v is None and cycle >= -1 and _ELEMENT.match(dpath):
                w = self.last_write(dpath, cycle)
                self._val_cache[key] = w[2] if w else None
            else:
                self._val_cache[key] = None if v is None or cycle < -1 else \
                    self.tr.at(v, Point(cycle=cycle))
        return self._val_cache[key]

    # ---- memories ----------------------------------------------------------------------
    # A trace often has no memory words (Icarus dumps no arrays); a read of mem[rd_ptr] is
    # then followed to the word the index names, and the word to the edge that wrote it.

    def element(self, dpath: str):
        """(the memory's design signal, word index) of a path like top.u.mem[2]; None when
        the path is no word of a memory in the design."""
        m = _ELEMENT.match(dpath)
        if not m:
            return None
        try:
            base = self.d.signal(m[1])
        except Exception:
            return None
        return base, int(m[2])

    def index_read(self, sig, text: str, cycle: int):
        """For a read of a whole memory in an assignment (out = mem[rd_ptr]): the word read
        at a cycle and the index signal, (word path, index path or None); None when the
        text indexes it by no plain name or number, or the index has no value."""
        if self.trace_var(sig.path) is not None:
            return None
        name = sig.path.rpartition(".")[2]
        m = re.search(rf"\b{re.escape(name)}\s*[\[(]\s*([A-Za-z_]\w*|\d+)\s*[\])]", text,
                      re.I if self.vhdl else 0)
        if not m:
            return None
        k, ipath = self._index_value(sig, m[1], cycle)
        return None if k is None else (f"{sig.path}[{k}]", ipath)

    def _index_value(self, sig, idx: str, cycle: int):
        if idx.isdigit():
            return int(idx), None
        ipath = f"{sig.path.rpartition('.')[0]}.{idx}"
        val = self.value(ipath, cycle)
        return (val if isinstance(val, int) else None), ipath

    def last_write(self, dpath: str, n: int, back: int = 20000):
        """The edge that wrote the memory word a path names, as seen at cycle n:
        (driver, cycle of the edge, value written or None, index path); None when no write
        is found in the cycles before."""
        el = self.element(dpath)
        if el is None:
            return None
        base, k = el
        name = base.path.rpartition(".")[2]
        flags = re.I if self.vhdl else 0
        writes = []
        for st in base.drivers():
            if st.kind in TRANSPARENT or not st.registered:
                continue
            m = re.search(rf"\b{re.escape(name)}\s*[\[(]\s*([A-Za-z_]\w*|\d+)\s*[\])]\s*<?=",
                          st.text, flags)
            rhs = re.search(r"<?=\s*([A-Za-z_]\w*)\s*;?\s*$", st.text)
            if m:  # a write of one word (a write of the whole memory is not followed)
                writes.append((st, m[1], rhs[1] if rhs else None))
        if not writes:
            return None
        v = self.trace_var(dpath)
        start = n - 1
        if v is not None:  # the trace has the word: the edge before it changed
            s = _since(self.tr, v, n)
            start = (s if s is not None and s <= n else n) - 1
        for c in range(start, max(-2, start - back), -1):
            for st, idx, rhs in writes:
                ipath = None
                if idx is not None:
                    kk, ipath = self._index_value(base, idx, c)
                    if kk != k:
                        continue
                inst = st.instance._i if st.instance is not None else None
                ok, _ = self.conditions(st._e.flow_id, inst, c) if inst is not None else \
                    (None, [])
                if ok:
                    val = None
                    if rhs is not None:
                        here = base.path.rpartition(".")[0]
                        val = self.value(f"{here}.{rhs}", c)
                    return st, c, val, ipath
            if v is not None:
                break
        return None

    def ref_value(self, inst, cycle: int, seen: dict | None = None):
        """The function exprtree's evaluator calls for a signal ref, at a cycle; each
        signal read goes into seen (path: value), when given."""
        def get(ref):
            sym_id, fkind, fa, fb = ref
            node = self.tracer.piece(inst, (sym_id, fkind, fa, fb, None, None),
                                     self._Edge("x", None, None))
            if node is None:
                return None
            val = self.value(node.path, cycle)
            if seen is not None:
                seen.setdefault(node.path, val)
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
        and each level: (text, holds, {signal path: value read})."""
        if flow_id is None:
            return True, []
        row = self.d.ix.one("SELECT ctx_id FROM flow WHERE id=?", (flow_id,))
        cid = row[0] if row else None
        levels = []
        ok: bool | None = True
        scope = self._scope_of(inst)
        while cid is not None:
            kind, text, expr, parent = self._ctx(cid)
            reads: dict = {}
            get = self.ref_value(inst, cycle, reads)
            if kind == "if":
                held = self._truth(expr, get) if not self.vhdl else \
                    self._vtruth(text, scope, cycle, reads)
                levels.append((f"if ({text})", held, reads))
            elif kind == "else":
                _, ptext, pexpr, pparent = self._ctx(parent)
                t = self._truth(pexpr, get) if not self.vhdl else \
                    self._vtruth(ptext, scope, cycle, reads)
                held = None if t is None else not t
                levels.append((f"else of if ({ptext})", held, reads))
                parent = pparent
            elif kind in ("item", "arm", "default", "arm_default") and self.vhdl:
                _, ptext, _, pparent = self._ctx(parent)
                held = self._vcase(ptext, parent, cid, kind, scope, cycle, reads)
                label = "others" if kind in ("default", "arm_default") else text
                levels.append((f"case ({ptext}) {label}", held, reads))
                parent = pparent
            elif kind in ("item", "arm", "default", "arm_default"):
                _, ptext, pexpr, pparent = self._ctx(parent)
                taken = self._case(pexpr, get)
                want = -1 if kind in ("default", "arm_default") else \
                    json.loads(expr)["item"] if expr else None
                held = None if taken is None or want is None else taken == want
                label = "default" if want == -1 else (text or f"item {want}")
                levels.append((f"case ({ptext}) {label}", held, reads))
                parent = pparent
            elif kind == "case":
                pass  # the selector level: its items say which branch
            else:  # a loop: the iteration is not known from the trace
                levels.append((f"{kind} ({text})", None, reads))
            if levels and levels[-1][1] is False:
                ok = False
            elif levels and levels[-1][1] is None and ok is not False:
                ok = None
            cid = parent
        levels.reverse()
        return ok, levels

    def _ctx(self, cid: int) -> tuple:
        """(kind, text, expr, parent) of a condition level; vhdl-scope has no expr."""
        if self.vhdl:
            kind, text, parent = self.d.ix.one(
                "SELECT kind, text, parent FROM ctx WHERE id=?", (cid,))
            return kind, text, None, parent
        return self.d.ix.one("SELECT kind, text, expr, parent FROM ctx WHERE id=?", (cid,))

    def _scope_of(self, inst) -> str | None:
        """The trace scope of a design instance (its path mapped into the trace)."""
        path = getattr(inst, "path", None)
        return self.to_trace(path) if path else None

    # VHDL: a condition is text; it is read as an expression over the instance's signals

    def _veval(self, text: str, scope: str | None, cycle: int, reads: dict):
        from . import expr as ex
        if scope is None or not text:
            return None
        try:
            e = ex.parse(text)
        except QueryError:
            return None
        now = {}
        for sg in ex.signals(e):
            hit = self.tr._vars("lower(path)=lower(?)", (f"{scope}.{sg.name}",))
            if not hit:
                head = sg.name.split("[")[0]
                hit = self.tr._vars("lower(path)=lower(?)", (f"{scope}.{head}",))
            if hit:
                sg.var = hit[0]
                val = self.tr.at(hit[0], Point(cycle=cycle)) if cycle >= -1 else None
                now[sg.var.shown] = val
                reads.setdefault(self.to_design(hit[0].path) or hit[0].path, val)
                continue
            val = self.tr.enum_value(sg.name)
            if val is None:
                return None
            sg.const = val
        return e, ex.Env(now)

    def _vtruth(self, text: str, scope: str | None, cycle: int, reads: dict) -> bool | None:
        from . import expr as ex
        got = self._veval(text, scope, cycle, reads)
        if got is None:
            return None
        t = ex.truth(*got)
        return None if t is None else bool(t)

    def _vcase(self, selector: str, case_id: int, item_id: int, kind: str,
               scope: str | None, cycle: int, reads: dict) -> bool | None:
        """Whether a VHDL case item is the one taken: its choices against the selector;
        others when no item before it matches."""
        items = [(i, k, t) for i, k, t in self.d.ix.q(
            "SELECT id, kind, text FROM ctx WHERE parent=? ORDER BY id", (case_id,))]
        def matches(text: str) -> bool | None:
            alts = [a.strip() for a in text.replace("|", ",").split(",") if a.strip()]
            res = [self._vtruth(f"({selector}) == ({a})", scope, cycle, reads) for a in alts]
            if True in res:
                return True
            return None if None in res else False
        if kind not in ("default", "arm_default"):
            return matches(next(t for i, k, t in items if i == item_id) or "")
        others = [matches(t or "") for i, k, t in items if k not in ("default", "arm_default")]
        if True in others:
            return False
        return None if None in others else True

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


def _at(n: int) -> str:
    """A cycle as printed; -1 is what the first edge samples (a reset at time 0)."""
    return f"@{n}" if n >= 0 else "before @0"


def _since(tr: Trace, v: Var, n: int) -> int | None:
    set_at, _ = tr.since(v, Point(cycle=n))
    return tr.cycle_of(set_at) if set_at is not None else None


def _driver_lines(j: Joined, sig, n: int, radix: str, indent: str, depth: int,
                  seen: set, out: list, records: list, why_not: str | None = None,
                  show_all: bool = False) -> None:
    """The drivers of a signal at cycle n, the active one first, its inputs below it.
    why shows the drivers not taken only with show_all; why-not shows them all, those
    that assign the value wanted first."""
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
        if not st.registered:
            ok, levels = _self_read(sig.path, ok, levels)
        rows.append((ok, st, at, levels))

    def assigns(st) -> str | None:
        return _assigns(j, st)

    # a combinational assignment of a constant that differs from the value the signal has
    # is not the last one in its block (next = '0, then next[k] = 1'b1 in a loop)
    overridden = set()
    if why_not is None and v is not None:
        now = tr.at(v, Point(cycle=n))
        for i, (ok, st, at, levels) in enumerate(rows):
            if ok and _overridden(j, sig.path, st, now):
                rows[i] = (False, st, at, levels)
                overridden.add(id(st))
    hidden = 0
    if why_not is not None:
        rows.sort(key=lambda r: (assigns(r[1]) != why_not, {True: 0, None: 1, False: 2}[r[0]]))
    else:
        rows.sort(key=lambda r: {True: 0, None: 1, False: 2}[r[0]])
        if not show_all and any(r[0] is not False for r in rows):
            hidden = sum(1 for r in rows if r[0] is False)
            rows = [r for r in rows if r[0] is not False]
    here = sig.path.rpartition(".")[0] + "."

    def short(path: str) -> str:
        return path[len(here):] if path.startswith(here) else path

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
        if id(st) in overridden:
            state = "overridden: the signal does not have the value it assigns"
        clock = f" {st.clock}" if st.clock else ""
        val_note = ""
        if why_not is not None and assigns(st):
            val_note = f"  (assigns {assigns(st)})"
        out.append(f"{indent}{mark} {st.kind}{clock} {_at(at)}, {where}: {st.text}  [{state}]"
                   f"{val_note}")
        rec = {"kind": st.kind, "file": st.file, "line": st.line, "cycle": at,
               "taken": ok, "conditions": [{"text": t, "holds": h, "reads": rd}
                                           for t, h, rd in levels]}
        records.append(rec)
        for text, held, rd in levels:
            h = {True: "true", False: "false", None: "unknown"}[held]
            ops = ", ".join(f"{short(p)} = {j.fmt_val(p, val, radix)}" for p, val in rd.items())
            out.append(f"{indent}     {text}: {h}" + (f"  ({ops})" if ops else ""))
        if ok is False:
            continue
        reads = _reads(j, st, at, sig.path)
        data = [f"{short(p)} = {j.fmt_val(p, j.value(p, at), radix)}" for p in reads]
        if data:
            out.append(f"{indent}     reads {_at(at)}: " + ", ".join(data))
        rec["reads"] = {p: j.value(p, at) for p in reads}
        if depth > 1 and ok:
            for p, s in reads.items():
                if p in seen or p == sig.path:
                    continue
                seen.add(p)
                val = j.value(p, at)
                out.append(f"{indent}     {p} = {j.fmt_val(p, val, radix)} {_at(at)}")
                if s is None:
                    _word_lines(j, p, at, radix, indent + "       ", depth - 1, seen, out,
                                records, show_all)
                else:
                    _driver_lines(j, s, at, radix, indent + "       ", depth - 1, seen, out,
                                  records, show_all=show_all)
    if why_not is None and hidden:
        out.append(f"{indent}({hidden} assignment{'s' if hidden > 1 else ''} not taken; "
                   "--all lists them)")


def _assigns(j: Joined, st) -> str | None:
    """The constant an assignment stores, as written; None for an expression."""
    if st.kind in TRANSPARENT or st._e.flow_id is None:
        return None
    row = j.d.ix.one("SELECT value FROM flow WHERE id=?", (st._e.flow_id,))
    return row[0] if row and row[0] else None


def _self_read(path: str, ok, levels: list):
    """A combinational block that reads what it assigns (if (next == '0) next = ...) reads
    the value so far in the block, not the one the trace shows at its end: unknown."""
    fixed = [(t, None if path in rd and h is not None else h, rd) for t, h, rd in levels]
    if fixed == levels:
        return ok, levels
    held = [h for _, h, _ in fixed]
    return (False if False in held else None if None in held else True), fixed


def _overridden(j: Joined, path: str, st, now) -> bool:
    """Whether a combinational assignment of a whole signal to a constant cannot be the
    last one in its block: the signal does not have that value."""
    if st.registered or st.kind in TRANSPARENT:
        return False
    c = _const(_assigns(j, st))
    name = re.escape(path.rpartition(".")[2])
    return c is not None and isinstance(now, int) and now != c and \
        re.match(rf"\s*(assign\s+)?{name}\s*<?=", st.text, re.I if j.vhdl else 0) is not None


def _text_reads(j: Joined, path: str, text: str) -> list[str]:
    """The design signals of the path's scope named on the right of an assignment's text
    (VHDL's when ... else conditions are not among its reads in the index)."""
    here = path.rpartition(".")[0]
    rhs = re.split(r"<=|(?<![=!<>])=(?!=)", text, maxsplit=1)
    out = []
    for tok in dict.fromkeys(re.findall(r"[A-Za-z_]\w*", rhs[-1] if len(rhs) > 1 else "")):
        q = f"{here}.{tok}"
        try:
            j.d.signal(q)
        except Exception:
            continue
        if j.trace_var(q) is not None:
            out.append(q)
    return out


def _const(text: str | None) -> int | None:
    """The value of a constant an assignment stores ('0, 4'b0010, 8'hff, 12, '1', "0101");
    None for anything else."""
    if not text:
        return None
    t = text.strip().replace("_", "")
    if t in ("'0", "'1'", "'0'") or t.isdigit():
        return {"'0": 0, "'0'": 0, "'1'": 1}.get(t, None) if not t.isdigit() else int(t)
    m = re.fullmatch(r"(\d+)?'[sS]?([bBoOdDhH])([0-9a-fA-F]+)", t)
    if m:
        return int(m[3], {"b": 2, "o": 8, "d": 10, "h": 16}[m[2].lower()])
    m = re.fullmatch(r'([xXbB]?)"([0-9a-fA-F]+)"', t)
    if m:
        try:
            return int(m[2], 16 if m[1].lower() == "x" else 2)
        except ValueError:
            return None
    return None


def _reads(j: Joined, st, at: int, target: str | None = None) -> dict:
    """The signals an assignment reads, {path: design signal}: a read of a memory with no
    words in the trace is the word its index names at the cycle (None: a word), and the
    index itself; for a write of a memory word (target), the index it is written at."""
    out: dict = {}
    el = j.element(target) if target else None
    if el is not None:
        name = el[0].path.rpartition(".")[2]
        m = re.search(rf"\b{re.escape(name)}\s*[\[(]\s*([A-Za-z_]\w*)\s*[\])]\s*<?=",
                      st.text, re.I if j.vhdl else 0)
        if m:
            ipath = f"{el[0].path.rpartition('.')[0]}.{m[1]}"
            try:
                out[ipath] = j.d.signal(ipath)
            except Exception:
                pass
    for s in st.data:
        hit = j.index_read(s, st.text, at)
        if hit is None:
            out.setdefault(s.path, s)
            continue
        word, ipath = hit
        out[word] = None
        if ipath is not None and ipath not in out:
            try:
                out[ipath] = j.d.signal(ipath)
            except Exception:
                pass
    return out


def _word_lines(j: Joined, word: str, n: int, radix: str, indent: str, depth: int,
                seen: set, out: list, records: list, show_all: bool = False) -> None:
    """The edge that wrote a memory word, its conditions and what it read."""
    w = j.last_write(word, n)
    if w is None:
        out.append(f"{indent}(no write to {word} found before {_at(n)})")
        return
    st, c, _, ipath = w
    here = word.rpartition(".")[0] + "."

    def short(path: str) -> str:
        return path[len(here):] if path.startswith(here) else path

    inst = st.instance._i if st.instance is not None else None
    ok, levels = j.conditions(st._e.flow_id, inst, c)
    clock = f" {st.clock}" if st.clock else ""
    out.append(f"{indent}<- {st.kind}{clock} {_at(c)}, {_short(st.file)}:{st.line}: {st.text}"
               "  [taken: the last write of this word]")
    rec = {"kind": st.kind, "file": st.file, "line": st.line, "cycle": c, "taken": ok,
           "word": word, "conditions": [{"text": t, "holds": h, "reads": rd}
                                        for t, h, rd in levels]}
    records.append(rec)
    for text, held, rd in levels:
        h = {True: "true", False: "false", None: "unknown"}[held]
        ops = ", ".join(f"{short(p)} = {j.fmt_val(p, val, radix)}" for p, val in rd.items())
        out.append(f"{indent}     {text}: {h}" + (f"  ({ops})" if ops else ""))
    reads = _reads(j, st, c)
    if ipath is not None and ipath not in reads:
        reads[ipath] = j.d.signal(ipath)
    out.append(f"{indent}     reads {_at(c)}: " + ", ".join(
        f"{short(p)} = {j.fmt_val(p, j.value(p, c), radix)}" for p in reads))
    rec["reads"] = {p: j.value(p, c) for p in reads}
    if depth > 1:
        for p, s in reads.items():
            if p in seen:
                continue
            seen.add(p)
            out.append(f"{indent}     {p} = {j.fmt_val(p, j.value(p, c), radix)} {_at(c)}")
            if s is None:
                _word_lines(j, p, c, radix, indent + "       ", depth - 1, seen, out, records,
                            show_all)
            else:
                _driver_lines(j, s, c, radix, indent + "       ", depth - 1, seen, out,
                              records, show_all=show_all)


def why(tr: Trace, name: str, at: str, depth: int, radix: str, design_db: str | None,
        not_value: str | None = None, show_all: bool = False) -> Result:
    if not tr.clock:
        raise QueryError("why counts cycles; the index has no clock")
    j = Joined(tr, design_db)
    p = tr.parse_at(at)
    n = p.cycle if p.cycle is not None else tr.cycle_of(p.tick)
    if n is None:
        raise QueryError(f"{at}: before the first cycle")
    word = _word_of(j, name)
    if word is not None:
        return _why_word(j, word, n, depth, radix, show_all)
    sig, v = j.signal_of(name)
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
    _driver_lines(j, sig, n, radix, "  ", depth, {sig.path}, r.lines, records, not_value,
                  show_all)
    r.records.append({"signal": sig.path, "trace": v.path, "cycle": n, "value": cur,
                      "since": s, "drivers": records})
    if not_value is not None:
        r.lines.append("(`--` not taken: the false condition is the reason; an assignment "
                       f"that gives {not_value} names it in `assigns`)")
    return r


def _word_of(j: Joined, name: str) -> str | None:
    """The design path of a memory word that the trace has no signal for: why follows it
    to its last write."""
    try:
        v = j.tr.one(name)
    except QueryError:
        v = None
    if v is not None:
        return None
    if j.element(name) is None or j.trace_var(name) is not None:
        return None
    return name


def _why_word(j: Joined, word: str, n: int, depth: int, radix: str, show_all: bool) -> Result:
    r = Result()
    cur = j.value(word, n)
    if cur is None and j.last_write(word, n) is None:
        r.lines.append(f"{word} @{n}: a memory word not in the trace, and no edge before "
                       f"{_at(n)} wrote it (its value is the initial one, or unknown)")
        r.records.append({"signal": word, "trace": None, "cycle": n, "value": None,
                          "since": None, "drivers": []})
        return r
    r.lines.append(f"{word} = {j.fmt_val(word, cur, radix)} @{n}"
                   + ("" if j.trace_var(word) is not None else
                      "  (a memory word, not in the trace: the value its last write stored)"))
    records: list = []
    _word_lines(j, word, n, radix, "  ", depth, {word}, r.lines, records, show_all)
    r.records.append({"signal": word, "trace": None, "cycle": n, "value": cur,
                      "since": records[0]["cycle"] + 1 if records else None,
                      "drivers": records})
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
                tp = j.to_trace(s.path)
                # a record or struct is its fields in a trace (req.valid, req.data)
                fields = [] if v is not None or tp is None else \
                    tr._vars("path GLOB ?", (tp.replace("[", "[[]") + ".*",))
                if v is not None:
                    seen_trace.add(v.path)
                elif fields:
                    seen_trace.update(f.path for f in fields)
                else:
                    design_only.append(s.path)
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
