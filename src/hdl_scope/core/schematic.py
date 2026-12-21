"""Logic schematics out of the index: the gates and flip-flops that drive a signal, and the
registers on each side of a clock domain crossing, as WaveDrom `assign` diagrams.

What the index records per assignment is which signals it writes and reads (data, control,
clock). The gates come from the source: for SystemVerilog the right-hand side of the
assignment is parsed with slang into & | ^ ~ ?: and the other operators. Where the source
cannot be read so (VHDL, a macro, a function call) the assignment is one box with its
inputs, which is still the right picture of what feeds what.

A register is a DFF box named by its clock; its D input is the assignment that loads it, and
EN the conditions around that assignment (an asynchronous reset's branch is left out). A
combinational signal is expanded into its own gates up to a depth; deeper signals, registers
and inputs are the leaves on the left.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from .index import QueryError

MAX_LEAVES = 40  # a cone wider than this is not a picture any more

# slang's syntax kinds -> WaveDrom gate names (& | ^ ~ are gates; the rest are boxes)
BINARY = {"BinaryAndExpression": "&", "BinaryOrExpression": "|", "BinaryXorExpression": "^",
          "BinaryXnorExpression": "~^", "LogicalAndExpression": "&",
          "LogicalOrExpression": "|", "EqualityExpression": "==",
          "InequalityExpression": "!=", "CaseEqualityExpression": "===",
          "CaseInequalityExpression": "!==", "WildcardEqualityExpression": "==?",
          "WildcardInequalityExpression": "!=?", "LessThanExpression": "<",
          "LessThanEqualExpression": "<=", "GreaterThanExpression": ">",
          "GreaterThanEqualExpression": ">=", "AddExpression": "+",
          "SubtractExpression": "-", "MultiplyExpression": "*", "DivideExpression": "/",
          "ModExpression": "%", "LogicalShiftLeftExpression": "<<",
          "LogicalShiftRightExpression": ">>", "ArithmeticShiftLeftExpression": "<<<",
          "ArithmeticShiftRightExpression": ">>>", "PowerExpression": "**"}
UNARY = {"UnaryBitwiseNotExpression": "~", "UnaryLogicalNotExpression": "~",
         "UnaryBitwiseAndExpression": "&r", "UnaryBitwiseOrExpression": "|r",
         "UnaryBitwiseXorExpression": "^r", "UnaryBitwiseNandExpression": "~&r",
         "UnaryBitwiseNorExpression": "~|r", "UnaryBitwiseXnorExpression": "~^r",
         "UnaryMinusExpression": "-"}
ASSOC = {"&", "|", "^", "+"}
ASSIGNS = ("NonblockingAssignmentExpression", "AssignmentExpression")


@dataclass
class Schematic:
    """WaveDrom `assign` items, and the same as text lines."""
    items: list = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    domains: dict[str, str] = field(default_factory=dict)  # clock label -> its root

    def wavejson(self, title: str | None = None) -> dict:
        src: dict = {"assign": self.items}
        if title:
            src["head"] = {"text": title}
        return src


def infix(t) -> str:
    """A tree as one line of text: DFF@clk(a & b)."""
    if not isinstance(t, list):
        return str(t)
    op, kids = str(t[0]), t[1:]
    if op.startswith("DFF"):
        clk = op.partition(" ")[2]
        inner = infix(kids[0]) if kids else ""
        en = f", en: {infix(kids[1])}" if len(kids) > 1 else ""
        return f"DFF@{clk}({inner}{en})"
    if op == "~" and len(kids) == 1:
        k = infix(kids[0])
        return f"~{k}" if not isinstance(kids[0], list) else f"~({k})"
    if op in ("?:",) and len(kids) == 3:
        return f"({infix(kids[0])} ? {infix(kids[1])} : {infix(kids[2])})"
    if op in BINARY.values() or op in ASSOC:
        return "(" + f" {op} ".join(infix(k) for k in kids) + ")"
    return f"{op}(" + ", ".join(infix(k) for k in kids) + ")"


class Builder:
    """Turns signals of a Design into gate trees."""

    def __init__(self, design, top_prefix: str | None = None):
        self.d = design
        self.sv = design.ix.kind.lang.endswith(".sv")
        self._trees: dict[str, object] = {}
        tops = [t.path for t in design.tops]
        self.top = top_prefix if top_prefix is not None else (tops[0] if len(tops) == 1
                                                               else "")
        self.domains: dict[str, str] = {}
        self.leaves = 0

    # ---- names ------------------------------------------------------------------------

    def name(self, path: str) -> str:
        if self.top and path.startswith(self.top + "."):
            return path[len(self.top) + 1:]
        return path

    def clock_of(self, steps) -> str:
        for st in steps:
            for clk in st.clocks:
                if clk.path in self._resets(st):
                    continue
                root = clk.source()
                label = self.name(root.path)
                self.domains[label] = root.path
                return label
        return "clk"

    def _resets(self, step) -> set[str]:
        """Signals of the event control other than its first edge: asynchronous resets."""
        clocks = step.clocks
        ev = step.clock or ""
        edges = re.findall(r"(?:posedge|negedge)\s+([\w.\[\]$]+)", ev)
        if len(edges) <= 1:
            return set()
        later = set(edges[1:])
        return {c.path for c in clocks if c.name in later or c.path.rpartition(".")[2] in later}

    # ---- the source of one assignment ----------------------------------------------------

    def _syntax(self, path: str):
        if path in self._trees:
            return self._trees[path]
        tree = None
        if self.sv and path and os.path.exists(path):
            try:
                import pyslang
                from pyslang import syntax

                defines, incdirs = self._build_options()
                po = pyslang.parsing.PreprocessorOptions()
                po.predefines = defines
                po.additionalIncludePaths = incdirs
                tree = syntax.SyntaxTree.fromFile(path, pyslang.SourceManager(),
                                                  pyslang.Bag([po]))
            except Exception:
                try:
                    from pyslang import syntax
                    tree = syntax.SyntaxTree.fromFile(path)
                except Exception:
                    tree = None
        self._trees[path] = tree
        return tree

    def _build_options(self) -> tuple[list[str], list[str]]:
        """The macros and include folders the index was built with (its slang arguments),
        so that the source is read the way it was elaborated."""
        import shlex

        try:
            args = shlex.split(self.d.ix.meta("args") or "")
            cwd = self.d.ix.meta("cwd") or "."
        except Exception:
            return [], []
        defines, incdirs = [], []
        it = iter(range(len(args)))
        for i in it:
            a = args[i]
            nxt = args[i + 1] if i + 1 < len(args) else ""
            if a in ("-D", "--define-macro"):
                defines.append(nxt)
                next(it, None)
            elif a.startswith("-D"):
                defines.append(a[2:])
            elif a.startswith("--define-macro="):
                defines.append(a.partition("=")[2])
            elif a.startswith("+define+"):
                defines += [d for d in a[len("+define+"):].split("+") if d]
            elif a in ("-I", "--include-directory"):
                incdirs.append(os.path.join(cwd, nxt))
                next(it, None)
            elif a.startswith("-I"):
                incdirs.append(os.path.join(cwd, a[2:]))
            elif a.startswith("+incdir+"):
                incdirs += [os.path.join(cwd, d) for d in a[len("+incdir+"):].split("+") if d]
        return defines, incdirs

    def _assignment(self, step, sig):
        """The syntax node of the assignment of sig at the step's line, and the tree."""
        tree = self._syntax(step.file)
        if tree is None or step.line is None:
            return None, None
        base = sig.name.split(".")[-1].split("[")[0]
        found = []
        sm = tree.sourceManager

        def visit(n):
            if n.kind.name in ASSIGNS:
                try:
                    line = sm.getLineNumber(n.sourceRange.start)
                except Exception:
                    return True
                if line == step.line:
                    lhs = _text(n.left)
                    head = re.split(r"[\[.\s]", lhs, maxsplit=1)[0]
                    if head == base or lhs.startswith(sig.name):
                        found.append(n)
            return True
        tree.root.visit(visit)
        if len(found) > 1:
            # several assignments of it on one line: the one that reads what the step reads
            want = {e.path.rpartition(".")[2].split("[")[0] for e in step.data}

            def score(n) -> tuple:
                names = set(re.findall(r"[A-Za-z_]\w*", _text(n.right)))
                return (len(names & want), -len(names - want) if not want else 0)
            found.sort(key=score, reverse=True)
        return (found[0], tree) if found else (None, tree)

    def _expr(self, node, inst: str, depth: int, seen: set):
        """A tree of the expression syntax; identifiers expanded `depth` more levels."""
        k = node.kind.name
        if k == "ParenthesizedExpression":
            return self._expr(node.expression, inst, depth, seen)
        if k in BINARY:
            op = BINARY[k]
            kids = [self._expr(node.left, inst, depth, seen),
                    self._expr(node.right, inst, depth, seen)]
            if op in ASSOC:
                flat = []
                for c in kids:
                    if isinstance(c, list) and c and c[0] == op:
                        flat += c[1:]
                    else:
                        flat.append(c)
                kids = flat
            return [op, *kids]
        if k in UNARY:
            inner = self._expr(node.operand, inst, depth, seen)
            op = UNARY[k]
            if op == "~" and isinstance(inner, list) and inner[0] in ("&", "|", "^"):
                return ["~" + inner[0], *inner[1:]]
            if op == "~" and isinstance(inner, list) and inner[0] == "~":
                return inner[1]
            return [op, inner]
        if k == "ConditionalExpression":
            pred = _text(node.predicate)
            try:
                conds = node.predicate.conditions
                cond = self._expr(conds[0].expr, inst, depth, seen) if len(conds) == 1 \
                    else pred
            except Exception:
                cond = pred
            return ["?:", cond, self._expr(node.left, inst, depth, seen),
                    self._expr(node.right, inst, depth, seen)]
        if k == "ConcatenationExpression":
            parts = [self._expr(e, inst, depth, seen) for e in _items(node.expressions)]
            return ["{}", *parts] if len(parts) > 1 else parts[0]
        return self._leaf(_text(node), inst, depth, seen)

    def _leaf(self, text: str, inst: str, depth: int, seen: set):
        self.leaves += 1
        m = re.match(r"^[A-Za-z_][\w$]*", text)
        if not m:
            return text
        try:
            sig = self.d.signal(f"{inst}.{m.group(0)}" if inst else m.group(0))
        except Exception:
            return text  # a parameter, an enum label, a constant
        if sig.kind not in ("net", "var"):
            return text
        named = self.name(sig.path) + text[len(m.group(0)):]
        if depth <= 0 or sig.path in seen or self.leaves > MAX_LEAVES:
            return named
        sub = self.cone(sig, depth, seen, expand_reg=False, select=text[len(m.group(0)):])
        return sub if sub is not None else named

    # ---- a signal -----------------------------------------------------------------------

    def _steps(self, sig):
        return [s for s in sig.drivers(clocks=True) if not s.is_assertion]

    def cone(self, sig, depth: int, seen: set | None = None, expand_reg: bool = True,
             select: str = ""):
        """The tree that drives sig: None for an input or a register (unless expand_reg)."""
        seen = set(seen or ()) | {sig.path}
        steps = self._steps(sig)
        if not steps:
            return None
        if all(s.is_port for s in steps):
            # through a port connection to what drives the other side
            ends = [e for s in steps for r, e in s.ends if r == "data"]
            if len(ends) == 1 and ends[0].path not in seen:
                sub = self.cone(ends[0], depth, seen, expand_reg)
                return sub if sub is not None else self.name(ends[0].path) + select
            return None
        regs = [s for s in steps if s.registered]
        if regs and not expand_reg:
            return None
        inst = steps[0].instance.path if steps[0].instance else ""
        if regs:
            return self._flop(sig, regs, inst, depth, seen)
        if select:
            return None  # a bit of a wider signal: leave it as the leaf
        trees = [self._rhs(s, sig, inst, depth - 1, seen) for s in steps]
        return trees[0] if len(trees) == 1 else self._mux(trees, steps)

    def _flop(self, sig, regs, inst: str, depth: int, seen: set):
        clk = self.clock_of(regs)
        data = []
        for st in regs:
            node, _ = self._assignment(st, sig)
            constant = node is not None and _is_constant(node.right)
            if constant and self._under_reset(node, st):
                continue
            if node is None and not st.data:
                continue  # a reset branch: no data read
            data.append((st, node))
        if not data:
            return [f"DFF {clk}", "const"]
        ds = [self._rhs(st, sig, inst, depth - 1, seen, node) for st, node in data]
        lhs = [_text(node.left) if node is not None else None for _, node in data]
        if len(ds) > 1 and None not in lhs and len(set(lhs)) == len(lhs) and \
                all(x != sig.name.split(".")[-1] for x in lhs):
            # parts written side by side (struct fields, bit ranges) under one condition
            d = ["{}", *ds]
            data = data[:1]
        else:
            d = ds[0] if len(ds) == 1 else self._mux(ds, [st for st, _ in data])
        en = None
        if len(data) == 1 and data[0][1] is not None:
            en = self._enable(data[0][1], data[0][0], inst, depth - 1, seen)
        return [f"DFF {clk}", d] + ([en] if en is not None else [])

    def _mux(self, trees: list, steps) -> list:
        """Several assignments: a MUX of their values, selected by what they are under."""
        uniq: list = []
        for t in trees:
            if t not in uniq:
                uniq.append(t)
        sel = list(dict.fromkeys(self.name(e.path) for st in steps for r, e in st.ends
                                 if r == "control" and e.path not in
                                 {p for x in steps for p in self._resets(x)}))
        return ["MUX", *uniq, *(["sel: " + ", ".join(sel)] if sel else [])]

    def _rhs(self, step, sig, inst: str, depth: int, seen: set, node=None):
        if node is None:
            node, _ = self._assignment(step, sig)
        if node is not None:
            return self._expr(node.right, inst, depth, seen)
        ins = [self.name(e.path) for r, e in step.ends if r in ("data", "control")]
        ins = list(dict.fromkeys(ins))
        if len(ins) == 1 and step.kind in ("assign", "port"):
            return ins[0]
        return [step.kind if step.kind not in ("port", "blackbox") else "logic",
                *(ins or ["?"])]

    def _under_reset(self, node, step) -> bool:
        """Whether an assignment sits in a branch taken on reset (the first if of a
        process whose condition names a reset), so it is not the flop's data."""
        resets = {p.rpartition(".")[2] for p in self._resets(step)}
        cond = self._conditions(node)
        if not cond:
            return False
        text = cond[0][0]
        names = set(re.findall(r"[A-Za-z_]\w*", text))
        return bool(names & resets) or bool(re.search(r"rst|reset", text, re.I))

    def _conditions(self, node) -> list[tuple]:
        """The if conditions around a statement, outermost first: (text, negated, the
        expression's syntax or None)."""
        out = []
        child, cur = node, node.parent
        while cur is not None:
            k = cur.kind.name
            if k == "ConditionalStatement":
                try:
                    pred = _text(cur.predicate)
                    conds = _items(cur.predicate.conditions)
                    expr = conds[0].expr if len(conds) == 1 else None
                except Exception:
                    pred, expr = "?", None
                neg = cur.elseClause is not None and _contains(cur.elseClause, child)
                out.append((pred, neg, expr))
            elif k in ("AlwaysFFBlock", "AlwaysBlock", "AlwaysCombBlock", "ContinuousAssign",
                       "ModuleDeclaration"):
                break
            child, cur = cur, cur.parent
        return list(reversed(out))

    def _enable(self, node, step, inst: str, depth: int, seen: set):
        conds = self._conditions(node)
        resets = {p.rpartition(".")[2] for p in self._resets(step)}
        terms = []
        for text, neg, expr in conds:
            names = set(re.findall(r"[A-Za-z_]\w*", text))
            if names & resets:
                continue
            leaf = self._expr(expr, inst, 0, seen) if expr is not None else text
            if neg and isinstance(leaf, list) and leaf[0] == "~":
                terms.append(leaf[1])
            elif neg:
                terms.append(["~", leaf])
            elif isinstance(leaf, list) and leaf[0] == "&":
                terms += leaf[1:]
            else:
                terms.append(leaf)
        case = _case_label(node)
        if case:
            terms.append(case)
        if not terms:
            return None
        return terms[0] if len(terms) == 1 else ["&", *terms]


def _text(node) -> str:
    """Source text of a syntax node without comments, directives or disabled code."""
    try:
        from pyslang import syntax

        p = syntax.SyntaxPrinter()
        p.setIncludeComments(False)
        p.setIncludeDirectives(False)
        p.setIncludeSkipped(False)
        text = p.print(node).str()
    except Exception:
        text = str(node)
    return " ".join(text.split())


def _items(seq) -> list:
    """The nodes of a separated list, without its commas."""
    return [e for e in seq if hasattr(e, "kind") and "Token" not in type(e).__name__
            and _text(e) not in ("", ",")]


def _contains(outer, inner) -> bool:
    try:
        a, b = outer.sourceRange, inner.sourceRange
        return a.start.offset <= b.start.offset and b.end.offset <= a.end.offset
    except Exception:
        return False


def _is_constant(node) -> bool:
    k = node.kind.name
    return k in ("IntegerLiteralExpression", "IntegerVectorExpression",
                 "UnbasedUnsizedLiteralExpression", "RealLiteralExpression") or \
        (k == "IdentifierName" and _text(node)[:1].isupper())


def _case_label(node) -> str | None:
    """`state_q: IDLE, SUM` when the statement is inside a case item."""
    cur = node.parent
    item = None
    while cur is not None:
        k = cur.kind.name
        if k in ("StandardCaseItem", "DefaultCaseItem") and item is None:
            item = cur
        if k == "CaseStatement" and item is not None:
            sel = _text(cur.expr)
            if item.kind.name == "DefaultCaseItem":
                return f"{sel}: default"
            labels = ", ".join(_text(e) for e in _items(item.expressions))
            return f"{sel} is {labels}"
        if k in ("AlwaysFFBlock", "AlwaysBlock", "AlwaysCombBlock"):
            break
        cur = cur.parent
    return None


def signal(design, name: str, depth: int = 2) -> Schematic:
    """The schematic of what drives one signal."""
    sig = design.signal(name)
    b = Builder(design, sig.instance.path)  # names inside its instance are bare
    tree = b.cone(sig, max(1, depth))
    if tree is None:
        raise QueryError(f"{sig.path}: nothing in the design drives it (an input?)")
    s = Schematic(domains=b.domains)
    out = b.name(sig.path)
    s.items.append([out, tree])
    s.lines.append(f"{out} <= {infix(tree)}")
    return s


def crossings(design, found: list, limit: int = 12) -> Schematic:
    """The registers on both sides of each crossing: the source registers in their clock,
    the one that receives them in its own."""
    b = Builder(design)
    s = Schematic()
    done: set[str] = set()
    for c in found[:limit]:
        for reg in (c.source, c.signal):
            if reg.path in done:
                continue
            done.add(reg.path)
            tree = b.cone(reg.whole if hasattr(reg, "whole") else reg,
                          1 if reg is c.source else 2)
            if tree is None:
                continue
            out = b.name(reg.path)
            s.items.append([out + (f" [{c.kind}]" if reg is c.signal else ""), tree])
            s.lines.append(f"{out} <= {infix(tree)}  [{c.kind}]" if reg is c.signal
                           else f"{out} <= {infix(tree)}")
    s.domains = b.domains
    if len(found) > limit:
        s.lines.append(f"... {len(found) - limit} more crossings not drawn")
    return s


def emit(out, sch: Schematic, path: str | None, title: str | None = None,
         lines: bool = True) -> None:
    """Text lines into an Output; with path, the WaveDrom diagram too (- prints only it)."""
    import json

    src = sch.wavejson(title)
    if not sch.items:
        out.note("(nothing to draw)")
        if path == "-":
            out.raw = json.dumps(src)
        return
    if path == "-":
        out.raw = json.dumps(src)
        return
    for line in sch.lines if lines else ():
        out.row(line, text=line)
    if path:
        from .. import wavedrom

        with open(path, "w") as f:
            if path.lower().endswith(".svg"):
                f.write(wavedrom.render(src))
            else:
                json.dump(src, f, indent=1)
                f.write("\n")
        out.note(f"wrote {path}: a WaveDrom logic diagram")


def cdc_diagram(ix, out, root: str | None, resets: bool, unsynced: bool, no_binds: bool,
                path: str) -> None:
    """`cdc --wavedrom`: the crossings `cdc` lists, drawn."""
    from .api import Design

    d = Design.of(ix)
    found = d.crossings(root, resets=resets, binds=not no_binds)
    if unsynced:
        found = [c for c in found if c.kind != "sync"]
    order = {"logic": 0, "1-flop": 1, "sync": 2, "reset": 3}
    found.sort(key=lambda c: (order.get(c.kind, 4), c.signal.path))
    emit(out, crossings(d, found), path, "clock domain crossings", lines=False)


def schematic_cmd(ix, out, name: str, depth: int, path: str | None) -> None:
    from .api import Design

    sch = signal(Design.of(ix), name, depth)
    emit(out, sch, path)
