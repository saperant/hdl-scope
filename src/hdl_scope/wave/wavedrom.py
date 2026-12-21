"""WaveDrom diagrams of a run: a timing diagram of some signals over some cycles, the same
signals in two runs side by side, and a register's bit fields (in one run or two).

The diagrams are WaveJSON (see hdl_scope.wavedrom): `--wavedrom FILE.json` writes it,
`--wavedrom FILE.svg` draws it, `--wavedrom -` prints it for `hdl-scope report`.
"""

from __future__ import annotations

import json
import os
import re

from .. import wavedrom as wd
from .query import Result, _columns, _samples
from .trace import Point, QueryError, Trace, Var
from .values import Text, Value

MAX_CYCLES = 96  # more is not readable on a page; a range picks the part that matters


def _short(path: str) -> str:
    return path.rpartition(".")[2]


def _brick(tr: Trace, v: Var, val: Value | None, radix: str) -> tuple[str, str | None]:
    """The wave character of a value, and its label for a bus."""
    width = v.bits or 1
    if val is None:
        return "x", None
    if isinstance(val, str) and not isinstance(val, Text):
        if set(val) == {"z"}:
            return "z", None
        if width == 1 or len(val) == 1:
            return ("z" if val == "z" else "x"), None
        if set(val) <= {"x", "z"}:
            return "x", None
        return "=", "0b" + val
    if width == 1 and isinstance(val, int) and not tr.label(v, val):
        return str(val & 1), None
    lab = tr.label(v, val)
    if lab is not None:
        return "=", lab
    if isinstance(val, (float, Text)):
        return "=", str(val)
    if radix == "dec":
        return "=", str(val)
    if radix == "bin":
        return "=", format(val, f"0{width}b")
    return "=", format(val, "x")


def lane(tr: Trace, v: Var, vals: list[Value | None], radix: str, name: str,
         hot: set[int] | None = None, colour: str = "=") -> dict:
    """One lane: a brick per value; bus values in `hot` (positions) get colour 9."""
    wave, data = [], []
    prev = None
    for i, val in enumerate(vals):
        ch, label = _brick(tr, v, val, radix)
        key = (ch, label, hot is not None and i in hot)
        if key == prev:
            wave.append(".")
            continue
        prev = key
        if ch == "=":
            ch = "9" if hot and i in hot else colour
            data.append(label)
        wave.append(ch)
    out = {"name": name, "wave": "".join(wave)}
    if data:
        out["data"] = data
    return out


def _range(tr: Trace, rng: str | None) -> tuple[int, int]:
    if not tr.clock:
        raise QueryError("a timing diagram has a column per cycle; the index has no clock "
                         "(`rebuild --clock SIG`)")
    t0, t1 = tr.range_ticks(rng)
    c0 = (tr.cycle_of(t0) or 0) if t0 is not None else 0
    c1 = tr.cycle_of(t1) if t1 is not None else len(tr.edges) - 1
    c1 = len(tr.edges) - 1 if c1 is None else c1
    if c1 < c0:
        raise QueryError(f"empty range {rng}")
    return c0, c1


def _marker(tr: Trace, at: str | None, c0: int, c1: int) -> int | None:
    if not at:
        return None
    p = tr.parse_at(at if at.startswith("@") else "@" + at)
    n = p.cycle if p.cycle is not None else tr.cycle_of(p.tick)
    if n is None or not c0 <= n <= c1:
        raise QueryError(f"--marker {at} is outside the range @{c0}..{c1}")
    return n


def _mark(src: dict, n: int, c0: int, label: str) -> None:
    """A vertical line at the start of cycle n, from the first lane to the last."""
    lanes = [x for x in _walk(src["signal"])]
    if len(lanes) < 2:
        return
    pos = n - c0
    for ln, letter in ((lanes[0], "A"), (lanes[-1], "B")):
        node = list(ln.get("node", "").ljust(pos + 1, "."))
        node[pos] = letter
        ln["node"] = "".join(node)
    src.setdefault("edge", []).append(f"A-B {label}")


def _walk(items: list):
    for it in items:
        if isinstance(it, dict) and "wave" in it:
            yield it
        elif isinstance(it, list):
            yield from _walk(it[1:] if it and isinstance(it[0], str) else it)


def _radix_note(radix: str) -> str:
    return {"hex": "; values in hex", "dec": "; values in decimal",
            "bin": ""}.get(radix, "")


def _clock_lane(tr: Trace, n: int) -> dict:
    return {"name": _short(tr.clock), "wave": "p" + "." * (n - 1)}


def timing(tr: Trace, names: list[str], rng: str | None, radix: str = "hex",
           marker: str | None = None, title: str | None = None) -> dict:
    """WaveJSON: the clock and the signals, a column per cycle of the range."""
    cols = _columns(tr, names)
    c0, c1 = _range(tr, rng)
    n = c1 - c0 + 1
    if n > MAX_CYCLES:
        raise QueryError(f"@{c0}..{c1} is {n} cycles; a diagram shows up to {MAX_CYCLES} "
                         "(give a range @A..B around what matters)")
    points = [tr.sample_tick(Point(cycle=k)) for k in range(c0, c1 + 1)]
    sig: list = [_clock_lane(tr, n)]
    for head, v in cols:
        if v.path == tr.clock:
            continue
        sig.append(lane(tr, v, _samples(tr, v, points), radix, head))
    src = {"signal": sig,
           "head": {"text": title or f"{os.path.basename(tr.meta['trace'])} @{c0}..{c1}",
                    "tick": c0},
           "foot": {"text": f"@N: cycle N of {tr.clock}" + _radix_note(radix)}}
    m = _marker(tr, marker, c0, c1)
    if m is not None:
        _mark(src, m, c0, f"@{m}")
    return src


def diff_timing(tr: Trace, other: Trace, names: list[str], radix: str, labels: tuple[str, str],
                rng: str | None = None, before: int = 4, after: int = 8) -> tuple[dict, int | None]:
    """WaveJSON: each signal in this run and the other, the cycles where they differ red,
    a marker at the first difference. Without a range: around the first difference."""
    from .diff import _cycles, _first_diff, _key

    roots_a = {p.split(".")[0] for p, in tr.con.execute("SELECT path FROM var")}
    roots_b = {p.split(".")[0] for p, in other.con.execute("SELECT path FROM var")}
    strip = roots_a != roots_b
    theirs = {_key(v.path, strip): v for v in other._vars("1", ())}
    last = min(len(tr.edges), len(other.edges)) - 1
    pairs = []
    for head, v in _columns(tr, names):
        w = theirs.get(_key(v.path, strip))
        if w is None:
            raise QueryError(f"{v.path}: not in the other run")
        pairs.append((head, v, w))
    firsts = [d[0] for _, v, w in pairs
              if (d := _first_diff(_cycles(tr, v), _cycles(other, w), last))]
    first = min(firsts) if firsts else None
    if rng:
        c0, c1 = _range(tr, rng)
        c1 = min(c1, last)
    elif first is not None:
        c0, c1 = max(0, first - before), min(last, first + after)
    else:
        c0, c1 = 0, min(last, before + after)
    if c1 - c0 + 1 > MAX_CYCLES:
        raise QueryError(f"@{c0}..{c1} is {c1 - c0 + 1} cycles; a diagram shows up to "
                         f"{MAX_CYCLES}")
    pts_a = [tr.sample_tick(Point(cycle=k)) for k in range(c0, c1 + 1)]
    pts_b = [other.sample_tick(Point(cycle=k)) for k in range(c0, c1 + 1)]
    a, b = labels
    sig: list = [_clock_lane(tr, c1 - c0 + 1)]
    heads = [h for h, _, _ in pairs]
    if len(heads) > 1 and all("." in h for h in heads):
        cut = os.path.commonprefix(heads).rpartition(".")[0]
        if cut:
            pairs = [(h[len(cut) + 1:], v, w) for h, v, w in pairs]
    for head, v, w in pairs:
        va, vb = _samples(tr, v, pts_a), _samples(other, w, pts_b)
        hot = {i for i, (x, y) in enumerate(zip(va, vb, strict=True)) if x != y}
        sig.append({})
        sig.append(lane(tr, v, va, radix, f"{head} ({a})", None, "5"))
        sig.append(lane(other, w, vb, radix, f"{head} ({b})", hot))
    sig = [s for i, s in enumerate(sig) if not (s == {} and i == 1)]
    src = {"signal": sig,
           "head": {"text": f"{a} against {b} @{c0}..{c1}", "tick": c0},
           "foot": {"text": f"red: the value in {b} differs from {a}; @N: cycle N of "
                            f"{tr.clock}" + _radix_note(radix)}}
    if first is not None and c0 <= first <= c1:
        _mark(src, first, c0, f"first difference @{first}")
    return src, first


# ------------------------------------------------------------------ bit fields

FIELD_SPEC = re.compile(r"^\s*([A-Za-z_][\w.]*)\s*[:=\[]\s*(\d+)\s*(?:[:\-]\s*(\d+))?\s*\]?\s*$")


def parse_fields(spec: str, width: int) -> list[tuple[str, int, int]]:
    """'mode:3:1,en:0' or 'mode[3:1] en[0]': (name, hi, lo), most significant first."""
    out = []
    for part in re.split(r"[,\s]+(?=[A-Za-z_])", spec.strip()):
        if not part.strip():
            continue
        m = FIELD_SPEC.match(part)
        if not m:
            raise QueryError(f"--fields {part!r}: write NAME:HI:LO or NAME:BIT "
                             "(e.g. mode:3:1,en:0)")
        hi = int(m.group(2))
        lo = int(m.group(3)) if m.group(3) is not None else hi
        hi, lo = max(hi, lo), min(hi, lo)
        if hi >= width:
            raise QueryError(f"--fields {part}: bit {hi} is outside the {width} bits")
        out.append((m.group(1), hi, lo))
    return sorted(out, key=lambda f: -f[1])


def design_fields(tr: Trace, v: Var, design_db: str | None) -> list[tuple[str, int, int]]:
    """The members of a packed struct, from the design index; [] when there is none or the
    signal is not a struct."""
    if not (design_db or tr.meta.get("design")
            or os.path.exists(os.path.join(".slang-scope", "index.db"))):
        return []
    try:
        from .design import Joined
        j = Joined(tr, design_db)
        sig, _ = j.signal_of(v.path)
        node = sig._n
        tinfo = getattr(j.d.ix, "tinfo", None)
        t = tinfo(node.sym.type_id) if tinfo else None
    except Exception:
        return []
    if not t or t[0] != "s":
        return []
    lo0 = v.lo if v.hi is not None else 0
    out = []
    for name, flo, fhi, _ftype in t[5]:
        if v.hi is not None and (fhi < v.lo or flo > v.hi):
            continue
        out.append((name, fhi - lo0, flo - lo0))
    return sorted(out, key=lambda f: -f[1])


def _bits_of(val: Value | None, width: int) -> str | None:
    """The value as width characters of 0 1 x z, most significant first."""
    if val is None:
        return "x" * width
    if isinstance(val, int) and not isinstance(val, bool):
        return format(val, f"0{width}b")[-width:]
    if isinstance(val, str) and not isinstance(val, Text) and set(val) <= set("01xz"):
        return val.rjust(width, val[0] if val and val[0] in "xz" else "0")[-width:]
    return None


def _field_text(bits: str | None, hi: int, lo: int) -> tuple[str, int | None]:
    """A field's value as printed, and as a number when every bit is known."""
    if bits is None:
        return "?", None
    w = len(bits)
    part = bits[w - 1 - hi: w - lo]
    if set(part) <= {"0", "1"}:
        n = int(part, 2)
        return (str(n) if hi == lo else f"0x{n:x}"), n
    if set(part) == {"x"}:
        return "x", None
    if set(part) == {"z"}:
        return "z", None
    return "0b" + part, None


def _auto_fields(width: int, a: str | None, b: str | None) -> list[tuple[str, int, int]]:
    """Without fields: runs of bits that differ and that do not (two runs), or the whole."""
    if a is None or b is None:
        return [("", width - 1, 0)]
    out = []
    start = width - 1
    for k in range(width - 1, -1, -1):
        same = a[width - 1 - k] == b[width - 1 - k]
        nxt_same = None if k == 0 else a[width - k] == b[width - k]
        if k == 0 or nxt_same != same:
            out.append(("", start, k))
            start = k - 1
    return out


def bits(tr: Trace, name: str, at: str, other: Trace | None, labels: tuple[str, str],
         fields_spec: str | None, design_db: str | None, radix: str) -> tuple[Result, dict]:
    """A register's bit fields at a place, in this run (and the other): text and WaveJSON."""
    v = tr.one(name)
    width = v.bits or 1
    p = tr.parse_at(at if at.startswith("@") else "@" + at)
    val = tr.at(v, p)
    a_bits = _bits_of(val, width)
    w = None
    b_val = None
    if other is not None:
        from .diff import _key
        strip = ({x.split(".")[0] for x, in tr.con.execute("SELECT path FROM var")}
                 != {x.split(".")[0] for x, in other.con.execute("SELECT path FROM var")})
        theirs = {_key(x.path, strip): x for x in other._vars("1", ())}
        w = theirs.get(_key(v.path, strip))
        if w is None:
            raise QueryError(f"{v.path}: not in the other run")
        if v.hi is not None:
            w = other.one(f"{w.path}[{v.hi}:{v.lo}]")
        b_val = other.at(w, other.parse_at(at if at.startswith("@") else "@" + at))
    b_bits = _bits_of(b_val, width) if other is not None else None
    source = "--fields"
    if fields_spec:
        fields = parse_fields(fields_spec, width)
    else:
        fields = design_fields(tr, v, design_db)
        source = "the design's struct" if fields else ""
    if not fields:
        fields = _auto_fields(width, a_bits, b_bits)
    # fill the bits no field names, so the picture has every bit
    covered = sorted(((hi, lo) for _, hi, lo in fields), reverse=True)
    full: list[tuple[str, int, int]] = list(fields)
    nxt = width - 1
    for hi, lo in covered:
        if hi < nxt:
            full.append(("", nxt, hi + 1))
        nxt = min(nxt, lo - 1)
    if nxt >= 0:
        full.append(("", nxt, 0))
    full.sort(key=lambda f: -f[1])
    a, b = labels
    where = tr.fmt_point(p)
    r = Result()
    head = f"{v.path} {where} = {tr.fmt(v, val, radix)} ({width} bits)"
    if other is not None:
        head += f" in {a}; {tr.fmt(v, b_val, radix)} in {b}"
    r.lines.append(head)
    rows = []
    differ = 0
    for fname, hi, lo in full:
        if not fname and not fields_spec and source == "" and other is None:
            pass
        rng_ = f"[{hi}:{lo}]" if hi != lo else f"[{hi}]"
        ta, na = _field_text(a_bits, hi, lo)
        row = {"field": fname or None, "hi": hi, "lo": lo, a: na if na is not None else ta}
        line = f"  {fname or '-':<14} {rng_:<9} {ta:<10}"
        if other is not None:
            tb, nb = _field_text(b_bits, hi, lo)
            row[b] = nb if nb is not None else tb
            diff = ta != tb
            differ += diff
            row["differs"] = diff
            line += f" {tb:<10}" + ("  differs" if diff else "")
        rows.append(row)
        r.lines.append(line.rstrip())
        r.records.append(row)
    cols = f"  {'field':<14} {'bits':<9} {a:<10}" + (f" {b:<10}" if other is not None else "")
    r.lines.insert(1, cols.rstrip())
    if source:
        r.lines.append(f"fields from {source}")
    if other is not None:
        r.findings = differ
        r.lines.append(f"{differ} of {len(full)} fields differ" if differ else
                       "the runs agree on every bit")
    # WaveJSON: fields least significant first. A field's value is a number when it is
    # short (WaveDrom prints its bits), else its text; with two runs, a line each.
    reg = []
    named = any(fname for fname, _, _ in full)

    def shown(bits_: str | None, hi: int, lo: int):
        text, num = _field_text(bits_, hi, lo)
        return num if num is not None and hi - lo < 8 else text

    for fname, hi, lo in sorted(full, key=lambda f: f[2]):
        f: dict = {"bits": hi - lo + 1}
        if other is None:
            if named:
                f["name"] = fname or ""
                f["attr"] = [shown(a_bits, hi, lo)]
            else:
                f["name"] = shown(a_bits, hi, lo)
        else:
            differs = _field_text(a_bits, hi, lo)[0] != _field_text(b_bits, hi, lo)[0]
            f["name"] = fname or ("differs" if differs and hi - lo >= 3 else
                                  "≠" if differs else "")
            f["attr"] = [shown(a_bits, hi, lo), shown(b_bits, hi, lo)]
            if differs:
                f["type"] = 7
        reg.append(f)
    lanes = max(1, -(-width // 32))
    src = {"reg": reg, "config": {"bits": width, "lanes": lanes}}
    if other is not None:
        src["config"]["rowlabels"] = ["field" if named else "", a, b]
    elif named:
        src["config"]["rowlabels"] = ["field", "value"]
    return r, src


def write(src: dict, path: str, r: Result) -> None:
    """--wavedrom PATH: - prints the JSON alone; .svg draws it; anything else is JSON."""
    if path == "-":
        r.lines[:] = [json.dumps(src)]
        r.records.append({"wavedrom": src})
        return
    with open(path, "w") as f:
        if path.lower().endswith(".svg"):
            f.write(wd.render(src))
        else:
            json.dump(src, f, indent=1)
            f.write("\n")
    r.lines.append(f"wrote {path}: a WaveDrom {wd.kind(src)} diagram"
                   + ("" if path.lower().endswith(".svg") else
                      " (WaveJSON: `hdl-scope report`, wavedrom.com, or --wavedrom F.svg)"))
    r.records.append({"wavedrom": os.path.abspath(path)})
