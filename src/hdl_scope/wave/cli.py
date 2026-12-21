"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys

from . import __version__, db, query
from .build import BuildError, build
from .trace import QueryError, Trace

EPILOG = """\
names:  a full path (top.u_fir.acc_q), a unique tail of one (u_fir.acc_q, acc_q) or a
        wildcard (*.acc_*); a bit select is taken too (top.bus[7:0]).
places: @N is cycle N of the indexed clock: the values its rising edge N+1 samples, so a
        register loaded at edge N shows its new value @N. @120ns, @1.5us is a time; with
        no clock, @N is the trace's ticks. @reset is the first cycle out of reset,
        @reset+N, @reset-N count from it. @clk_b:N is cycle N of another clock, and
        --domain clk_b counts every @N and cycle in that clock (clk_b:neg: falling edges).
        A range is @A..B; either end may be left out.
output: one result per line. --json gives records instead.
"""


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wave-scope", description="Questions about simulation traces (VCD, FST).",
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", help="index file (default: nearest .wave-scope/trace.db)")
    common.add_argument("--domain", metavar="CLOCK",
                        help="count cycles of another clock of the index (SIG, SIG:neg)")
    common.add_argument("--json", action="store_true", help="print JSON records")
    common.add_argument("--envelope", action="store_true",
                        help="print one JSON object: the records with the tool version, "
                             "the command, its findings and exit status; errors too")
    common.add_argument("--fail", action="store_true",
                        help="exit with status 3 when there are findings: failed checks "
                             "(check), signals with x (xcheck), differences (diff), "
                             "glitches (glitches), protocol breaks and mismatches (txn); for CI")
    common.add_argument("--limit", type=int, default=60,
                        help="maximum result rows, 0 = no limit (default 60)")
    common.add_argument("--radix", choices=["hex", "dec", "bin"], default="hex",
                        help="how vectors are printed (default hex)")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    def add(name: str, help_: str, *args: tuple) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_, parents=[common], description=help_)
        for flags, kw in args:
            sp.add_argument(*flags, **kw)
        return sp

    clock = (("--clock",), dict(help="the signal whose rising edges are cycles (default: "
                                     "the clock-like signal with the most edges)"))
    reset = (("--reset",), dict(help="the reset (default: a 1-bit signal named like one that "
                                     "starts asserted and is released)"))
    edge = (("--edge",), dict(choices=["pos", "neg"], help="the clock edge that starts a "
                                                           "cycle (default pos)"))
    part = ((("--scope",), dict(action="append", metavar="SCOPE",
                                help="index only the signals under this scope (repeatable; "
                                     "clocks and resets are always kept)")),
            (("--from",), dict(dest="start_at", metavar="TIME",
                               help="index only from this time on (e.g. 120us)")),
            (("--to",), dict(dest="stop_at", metavar="TIME",
                             help="index only up to this time")))
    index = (("--index",), dict(metavar="DB", help="slang-scope's index of the design, for "
                                                   "why, why-not and unmatched"))
    add("build", "index a VCD or FST trace",
        (("--trace",), dict(required=True, help="the trace file")), clock, reset, edge, *part,
        index,
        (("--out",), dict(help=f"index to write (default {db.DEFAULT_DB})")))
    add("rebuild", "index the same trace again (after a new simulation run)", clock, reset,
        edge, *part, index)
    add("status", "what the index holds: trace, signals, clock, whether it is stale")
    add("signals", "names in the trace", (("pattern",), dict(nargs="?")))
    add("value", "the value of signals at a cycle or time, since when, and the one before",
        (("at",), dict(help="@CYCLE or @TIME")),
        (("names",), dict(nargs="+", metavar="name")))
    add("changes", "every change of a signal, regular runs (a count, a toggle) folded",
        (("name",), {}),
        (("range",), dict(nargs="?", help="@A..B")),
        (("--no-fold",), dict(action="store_true", help="one line per change")))
    add("show", "a table of signals over cycles: a row per cycle, a column per signal",
        (("args",), dict(nargs="+", metavar="name", help="signals, and a range @A..B "
                                                         "anywhere among them")),
        (("--no-fold",), dict(action="store_true",
                              help="print every row (default: repeated rows folded)")))
    add("scopes", "the instance tree, with how many signals each scope holds",
        (("pattern",), dict(nargs="?")))
    add("ports", "an instance's ports, their directions, and values at a place",
        (("inst",), dict(help="an instance: a full scope path or a unique tail")),
        (("at",), dict(nargs="?", help="@CYCLE or @TIME")))
    add("check", "check a temporal property (a |-> ##[1:4] b) at every cycle; the failures",
        (("prop",), dict(nargs="+", help="e.g. 'in_valid && !in_ready |=> in_valid' "
                                         "(quote it for the shell)")),
        (("--in",), dict(dest="range", help="only attempts in @A..B (default @reset..)")),
        (("--first",), dict(type=int, help="only the first N runs of failures")),
        (("--strict",), dict(action="store_true", help="an attempt still open at the end of "
                                                       "the trace fails")))
    add("txn", "transfers on a valid/ready interface, with stalls and throughput; no name: "
        "the interfaces found",
        (("name",), dict(nargs="?", help="an interface: its scope and prefix (u_acc.in)")),
        (("range",), dict(nargs="?", help="@A..B (default @reset..)")),
        (("--to",), dict(help="another interface: the latency from each transfer (packet, "
                              "when only this one has last) to the one it pairs with "
                              "(by id, when both carry one)")),
        (("--valid",), dict(metavar="SIG", help="name the interface signal by signal: "
                                                "its valid")),
        (("--ready",), dict(metavar="SIG", help="its ready (none: always ready)")),
        (("--data",), dict(metavar="SIG", action="append",
                           help="a data signal (repeat; replaces the ones found)")),
        (("--expect",), dict(metavar="FILE", help="the transfers expected, a line each: "
                                                  "values in data order or name=value")),
        (("--bursts",), dict(action="store_true", help="a line per burst (packet, by last): "
                                                       "beats, id, response, data")))
    add("diff", "this run against another: the first cycle where they differ, and what",
        (("other",), dict(help="the other run's trace (indexed beside this one) or index")),
        (("names",), dict(nargs="*", metavar="name",
                          help="only these signals (default: every one in both)")),
        (("--first",), dict(action="store_true",
                            help="only the signals that differ at the first cycle")),
        (("--wavedrom",), dict(metavar="FILE", help="draw the signals named in both runs "
                                                    "around the first difference: WaveDrom "
                                                    "FILE.json, FILE.svg, or - (print JSON)")),
        (("--window",), dict(metavar="@A..B", help="the cycles to draw (default: 4 before "
                                                    "the first difference to 8 after)")))
    add("export", "signals to a CSV (a row per cycle), a smaller VCD, or a GTKWave save file",
        (("args",), dict(nargs="+", metavar="name", help="signals, and a range @A..B")),
        (("--csv",), dict(metavar="FILE")), (("--vcd",), dict(metavar="FILE")),
        (("--gtkw",), dict(metavar="FILE")),
        (("--wavedrom",), dict(metavar="FILE", help="a WaveDrom timing diagram, a column per "
                                                    "cycle: FILE.json (WaveJSON), FILE.svg, "
                                                    "or - (print the JSON)")),
        (("--title",), dict(help="the diagram's title (--wavedrom)")),
        (("--marker",), dict(metavar="@T", help="the GTKWave marker's place; with "
                                                "--wavedrom, a line at that cycle")))
    add("bits", "a register's bit fields at a cycle, in this run or against another run "
        "(--vs): which fields differ; --wavedrom draws the map",
        (("name",), {}), (("at",), dict(help="@CYCLE or @TIME")),
        (("--vs",), dict(metavar="OTHER", help="the other run's trace or index")),
        (("--fields",), dict(metavar="SPEC", help="the fields, NAME:HI:LO or NAME:BIT, comma "
                                                  "separated (default: the members of a "
                                                  "packed struct in the design index)")),
        (("--wavedrom",), dict(metavar="FILE", help="a WaveDrom register diagram: "
                                                    "FILE.json, FILE.svg, or - (print JSON)")),
        (("--design",), dict(metavar="DB", help="the design index for struct fields")))
    design = (("--design",), dict(metavar="DB", help="slang-scope's index (default: the one "
                                                     "given to build, or the nearest "
                                                     ".slang-scope/index.db)"))
    add("why", "why a signal has its value at a cycle: the assignment that drove it, the "
        "branch taken, the values it read (needs slang-scope)",
        (("name",), {}), (("at",), dict(help="@CYCLE or @TIME")),
        (("--depth",), dict(type=int, default=1, help="steps back through the active "
                                                      "drivers' inputs (default 1)")),
        (("--all",), dict(action="store_true", dest="show_all",
                          help="also the assignments not taken")),
        (("--vs",), dict(metavar="PASS", help="a passing run (trace or index): start where "
                                              "the signal first differs from it and follow "
                                              "the inputs that differ to where the runs part")),
        (("--vs-design",), dict(metavar="DB", help="the passing run's design index, when it "
                                                    "is not the one its trace index names")),
        design)
    add("why-not", "why a signal does not have a value at a cycle: the assignments and the "
        "conditions that were false", (("name",), {}),
        (("eq",), dict(metavar="==")), (("want",), dict(metavar="VALUE")),
        (("at",), dict(help="@CYCLE or @TIME")), design)
    add("unmatched", "design signals not in the trace, and trace signals not in the design",
        design)
    add("cover", "the values a signal took, cycles in each, transitions; enum states never "
        "reached", (("name",), {}),
        (("range",), dict(nargs="?", help="@A..B (default @reset..)")))
    add("toggles", "signals, or bits, that never changed, never rose or never fell",
        (("pattern",), dict(nargs="?", help="only signals whose path matches")),
        (("--in",), dict(dest="range", help="only in @A..B (default @reset..)")))
    add("glitches", "signals that change more than once within a cycle (pulses the clock "
        "does not see)",
        (("pattern",), dict(nargs="?", help="only signals whose path matches")),
        (("--in",), dict(dest="range", help="only in @A..B")))
    add("xcheck", "signals with x or z bits, from @reset on unless a range is given",
        (("pattern",), dict(nargs="?", help="only signals whose path matches")),
        (("--in",), dict(dest="range", help="only in @A..B (default @reset..)")),
        (("--exclude",), dict(metavar="PATTERN", action="append", default=[],
                              help="leave out signals whose path matches (repeat), "
                                   "e.g. '*.unused_*' or '*_dbg'")))
    add("when", "the cycles (or times) where a condition holds",
        (("cond",), dict(nargs="+", help="e.g. 'out_valid && !out_ready' "
                                         "(quote it for the shell)")),
        (("--in",), dict(dest="range", help="only in @A..B")),
        (("--first",), dict(type=int, help="only the first N runs")))
    return p


def _run(args) -> query.Result:
    if args.cmd in ("build", "rebuild"):
        return _build(args)
    tr = Trace.open(args.db, args.domain)
    if not db.is_fresh(db.find_db(args.db), tr.meta["trace"]):
        print("wave-scope: warning: the trace changed after this index was built (or is "
              "gone); answers are from the old run: `wave-scope rebuild`", file=sys.stderr)
    if args.cmd == "status":
        return query.status(tr)
    if args.cmd == "signals":
        return query.signals(tr, args.pattern, args.limit)
    if args.cmd == "value":
        at, names = args.at, args.names
        if not at.startswith("@") and names and names[-1].startswith("@"):
            at, names = names[-1], [at] + names[:-1]  # `value SIG @T` reads as naturally
        return query.value(tr, names, at, args.radix)
    if args.cmd == "changes":
        return query.changes(tr, args.name, args.range, args.radix, args.limit,
                             fold=not args.no_fold)
    if args.cmd == "show":
        rng = [a for a in args.args if a.startswith("@")]
        names = [a for a in args.args if not a.startswith("@")]
        if len(rng) > 1:
            raise QueryError("show takes one range @A..B")
        if rng and ".." not in rng[0]:
            rng = [f"{rng[0]}..{rng[0]}"]
        if not names:
            raise QueryError("show needs at least one signal")
        return query.show(tr, names, rng[0] if rng else None, args.radix, args.limit,
                          fold=not args.no_fold)
    if args.cmd == "scopes":
        return query.scopes(tr, args.pattern, args.limit)
    if args.cmd == "ports":
        inst, at = args.inst, args.at
        if inst.startswith("@") and at:
            inst, at = at, inst
        return query.ports(tr, inst, at, args.radix)
    if args.cmd == "check":
        from .check import check
        return check(tr, " ".join(args.prop), args.range, args.first, args.limit,
                     args.strict, args.radix)
    if args.cmd == "txn":
        from .txn import txn
        name, rng = args.name, args.range
        if name and name.startswith("@"):
            name, rng = rng, name
        return txn(tr, name, rng, args.radix, args.limit, args.to, args.valid, args.ready,
                   args.data, args.expect, args.bursts)
    if args.cmd == "diff":
        from .diff import diff, open_other
        other = open_other(tr, args.other, db.find_db(args.db))
        here = os.path.basename(tr.meta["trace"])
        there = os.path.basename(other.meta["trace"])
        if here == there:
            here, there = "this", "other"
        if args.wavedrom:
            from . import wavedrom
            r = diff(tr, other, args.names, args.first, args.radix, args.limit, (here, there))
            names = args.names or [x["signal"] for x in r.records
                                   if x["cycle"] == r.records[0]["cycle"]][:8]
            if not names:
                raise QueryError("the runs do not differ: name the signals to draw")
            src, _ = wavedrom.diff_timing(tr, other, names, args.radix, (here, there),
                                          args.window)
            wavedrom.write(src, args.wavedrom, r)
            return r
        return diff(tr, other, args.names, args.first, args.radix, args.limit, (here, there))
    if args.cmd == "export":
        from .export import export
        rng = [a for a in args.args if a.startswith("@")]
        names = [a for a in args.args if not a.startswith("@")]
        if len(rng) > 1:
            raise QueryError("export takes one range @A..B")
        if args.wavedrom:
            from . import wavedrom
            r = export(tr, names, rng[0] if rng else None, args.csv, args.vcd, args.gtkw,
                       args.marker) if (args.csv or args.vcd or args.gtkw) else query.Result()
            src = wavedrom.timing(tr, names, rng[0] if rng else None, args.radix,
                                  args.marker, args.title)
            wavedrom.write(src, args.wavedrom, r)
            return r
        return export(tr, names, rng[0] if rng else None, args.csv, args.vcd, args.gtkw,
                      args.marker)
    if args.cmd == "bits":
        from . import wavedrom
        name, at = args.name, args.at
        if name.startswith("@"):
            name, at = at, name
        other = None
        labels = ("this", "other")
        if args.vs:
            from .diff import open_other
            other = open_other(tr, args.vs, db.find_db(args.db))
            here = os.path.basename(tr.meta["trace"])
            there = os.path.basename(other.meta["trace"])
            labels = (here, there) if here != there else labels
        r, src = wavedrom.bits(tr, name, at, other, labels, args.fields, args.design,
                               args.radix)
        if args.wavedrom:
            wavedrom.write(src, args.wavedrom, r)
        return r
    if args.cmd in ("why", "why-not", "unmatched"):
        from . import design as dz
        if args.cmd == "unmatched":
            return dz.unmatched(tr, args.design, args.limit)
        name, at = args.name, args.at
        if name.startswith("@"):
            name, at = at, name
        if args.cmd == "why" and args.vs:
            from .diff import open_other
            from .whyvs import why_vs
            other = open_other(tr, args.vs, db.find_db(args.db))
            return why_vs(tr, other, name, at, args.radix, args.design, args.vs_design)
        if args.cmd == "why":
            return dz.why(tr, name, at, args.depth, args.radix, args.design,
                          show_all=args.show_all)
        if args.eq != "==":
            raise QueryError("why-not SIG == VALUE @T")
        return dz.why(tr, name, at, 1, args.radix, args.design, args.want)
    if args.cmd == "cover":
        return query.cover(tr, args.name, args.range, args.radix, args.limit)
    if args.cmd == "toggles":
        return query.toggles(tr, args.pattern, args.range, args.limit)
    if args.cmd == "glitches":
        return query.glitches(tr, args.pattern, args.range, args.limit)
    if args.cmd == "xcheck":
        return query.xcheck(tr, args.pattern, args.range, args.limit, args.exclude)
    if args.cmd == "when":
        return query.when(tr, " ".join(args.cond), args.range, args.first, args.limit)
    raise QueryError(f"unknown command {args.cmd}")


def _build(args) -> query.Result:
    if args.cmd == "rebuild":
        path, meta = db.read_meta(args.db)
        trace, out = meta["trace"], path
        clock = args.clock or meta.get("clock_arg") or None
        reset = args.reset or meta.get("reset_arg") or None
        edge = args.edge or meta.get("edge") or "pos"
        scopes = args.scope or (meta.get("scopes") or "").split() or None
        start_at = args.start_at or meta.get("from") or None
        stop_at = args.stop_at or meta.get("to") or None
        design = args.index or meta.get("design") or None
    else:
        trace, out, clock = args.trace, args.out or args.db or db.DEFAULT_DB, args.clock
        reset, edge = args.reset, args.edge or "pos"
        scopes, start_at, stop_at = args.scope, args.start_at, args.stop_at
        design = args.index
    if design and not os.path.exists(design):
        raise BuildError(f"--index {design}: no such file (`slang-scope build ...` writes "
                         ".slang-scope/index.db, `vhdl-scope build ...` .vhdl-scope/index.db)")
    s = build(trace, out, clock, reset, edge, scopes, start_at, stop_at,
              os.path.abspath(design) if design else None)
    r = query.Result()
    cyc = (f"; {s['cycles']} cycles of {s['clock']}" if s["clock"]
           else "; no clock found, @ takes times (--clock SIG names one)")
    r.lines.append(f"indexed {s['vars']} names of {s['signals']} signals, {s['changes']} "
                   f"changes from {trace} into {out} in "
                   f"{s['seconds']:.1f}s{cyc}")
    dropped = _vcd_dropped(trace)
    if dropped:
        s["dropped"] = dropped
        r.lines.append(f"note: the VCD says {len(dropped)} signals were left out of it "
                       f"({', '.join(dropped[:4])}{', ...' if len(dropped) > 4 else ''}): "
                       "GHDL writes no enums or records to a VCD; dump with --wave=FILE.ghw "
                       "or --fst=FILE.fst for every signal")
    r.records.append(s)
    return r


def _vcd_dropped(trace: str) -> list[str]:
    """The signals a VCD's header says it left out (GHDL: `$comment x is not handled $end`)."""
    if not trace.lower().endswith(".vcd"):
        return []
    out = []
    try:
        with open(trace, errors="replace") as f:
            for line in f:
                if "$enddefinitions" in line:
                    break
                m = re.search(r"\$comment\s+(\S+) is not handled", line)
                if m:
                    out.append(m.group(1))
    except OSError:
        return []
    return out


def main(argv: list[str] | None = None) -> int:
    p = parser()
    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return 2
    env = getattr(args, "envelope", False)
    try:
        res = _run(args)
    except (db.Error, sqlite3.Error) as e:
        msg = str(e) if isinstance(e, db.Error) else \
            f"the index cannot be read ({e}); `wave-scope rebuild`"
        if env:
            print(json.dumps(_envelope(args, argv, None, 1, msg), indent=1))
        else:
            print(f"wave-scope: {msg}", file=sys.stderr)
        return 1
    code = 3 if getattr(args, "fail", False) and res.findings else 0
    if env:
        print(json.dumps(_envelope(args, argv, res, code), indent=1))
    elif getattr(args, "json", False):
        print(json.dumps(res.records, indent=1))
    else:
        from ..color import lines
        for line in lines(res.lines):
            print(line)
    return code


ENVELOPE_SCHEMA = 1  # bumped when a field of the envelope changes meaning


def _envelope(args, argv, res, code: int, error: str | None = None) -> dict:
    """The --envelope object: what ran, with which tool, and what it found."""
    return {"tool": "wave-scope", "version": __version__, "schema": ENVELOPE_SCHEMA,
            "command": args.cmd, "argv": list(sys.argv[1:] if argv is None else argv),
            "db": getattr(args, "db", None), "exit": code, "error": error,
            "findings": res.findings if res is not None else None,
            "records": res.records if res is not None else [],
            "text": res.lines if res is not None else []}

if __name__ == "__main__":
    sys.exit(main())
