"""WaveDrom (https://wavedrom.com): WaveJSON in, SVG out, in plain Python.

hdl-scope writes three kinds of WaveJSON:

  signal   a timing diagram: the cycles of some signals (`wave export --wavedrom`, `wave diff
           --wavedrom`)
  reg      a register's bit fields (`wave bits --wavedrom`)
  assign   a logic schematic: gates, flip-flops and the signals between them
           (`sv schematic --wavedrom`, `sv cdc --wavedrom`)

The JSON is WaveDrom's own, so the WaveDrom editor, its command line and the documentation
tools with a WaveDrom plugin (Sphinx, AsciiDoctor, MkDocs) draw it too. `render` draws it
here without them, for `hdl-scope report` and for `--wavedrom FILE.svg`. It draws the part of
WaveDrom that a diagram of a run or a design uses: every wave character (0 1 x z = 2-9 . | p n
P N h l H L u d), data labels, groups, `period`, `phase`, `node` and `edge` (straight, curved,
right-angled, with arrows and labels), `head` and `foot` with `tick` / `tock`, `config.hscale`;
bit fields with `bits name attr type`, `config.lanes`, `config.hspace`; and gate trees
(& | ^ ~& ~| ~^ ~ = and any other name as a box, `DFF ...` as a flip-flop).
"""

from __future__ import annotations

import json
import math
from html import escape

FONT = "Helvetica, Arial, sans-serif"
MONO = "Menlo, Consolas, 'DejaVu Sans Mono', monospace"

# WaveDrom's colours for the data bricks 2-9 (2 and = are white)
DATA_FILL = {"2": "#ffffff", "=": "#ffffff", "3": "#ffffb4", "4": "#ffe0b9", "5": "#b9e0ff",
             "6": "#ccfdfe", "7": "#cdfdc5", "8": "#f0c1fb", "9": "#f6b5b0"}
# bit field types, as WaveDrom colours them
REG_FILL = {0: "#ffffff", 1: "#e6e6e6", 2: "#ffd9b3", 3: "#ffffb3", 4: "#c7f2c4",
            5: "#b3e0ff", 6: "#d9c7f5", 7: "#f9c4c4"}
# a colour per clock domain in a schematic
DOMAIN_FILL = ["#dbeafe", "#fde2c4", "#d6f5d6", "#f3d4f5", "#fff3b0", "#d4f1f4", "#f8d0d0"]
INK = "#1f2328"
LABEL = "#0b4f9c"
GRID = "#d0d7de"


class WaveDromError(ValueError):
    """The WaveJSON is not something this renderer can draw."""


def text_width(text: str, size: float) -> float:
    """A generous estimate of the width of a line of sans-serif text."""
    wide = sum(1 for c in text if c.isupper() or c in "mwMW@%")
    narrow = sum(1 for c in text if c in "il.,:;|![]()'`1 ")
    return size * (0.56 * len(text) + 0.12 * wide - 0.25 * narrow)


def _t(x: float, y: float, text: str, size: float = 11, anchor: str = "middle",
       fill: str = INK, weight: str = "normal", family: str = FONT, extra: str = "") -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-family="{family}" font-size="{size}" '
            f'text-anchor="{anchor}" fill="{fill}" font-weight="{weight}"{extra}>'
            f"{escape(str(text))}</text>")


def _svg(width: float, height: float, body: list[str], defs: str = "") -> str:
    w, h = math.ceil(width), math.ceil(height)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" class="wavedrom">'
            + (f"<defs>{defs}</defs>" if defs else "")
            + f'<rect width="{w}" height="{h}" fill="#ffffff"/>' + "".join(body) + "</svg>")


def parse(source: str | dict) -> dict:
    """WaveJSON from text: JSON, or WaveDrom's relaxed JSON5 (bare keys, single quotes,
    trailing commas), which is what people write by hand."""
    if isinstance(source, dict):
        return source
    try:
        return json.loads(source)
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(_json5(source))
    except json.JSONDecodeError as e:
        raise WaveDromError(f"not WaveJSON: {e}") from None


def _json5(text: str) -> str:
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            j, buf = i + 1, []
            while j < n and text[j] != c:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j:j + 2])
                    j += 2
                    continue
                buf.append('\\"' if text[j] == '"' else text[j])
                j += 1
            out.append('"' + "".join(buf) + '"')
            i = j + 1
        elif c == "/" and text[i:i + 2] == "//":
            while i < n and text[i] != "\n":
                i += 1
        elif c.isalpha() or c == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            word = text[i:j]
            k = j
            while k < n and text[k] in " \t\r\n":
                k += 1
            if k < n and text[k] == ":" and word not in ("true", "false", "null"):
                out.append(f'"{word}"')
            else:
                out.append(word)
            i = j
        elif c in ",":
            k = i + 1
            while k < n and text[k] in " \t\r\n":
                k += 1
            if k < n and text[k] in "]}":
                i += 1
                continue
            out.append(c)
            i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def kind(src: dict) -> str:
    for k in ("signal", "reg", "assign"):
        if k in src:
            return k
    raise WaveDromError("WaveJSON needs a signal, reg or assign key")


def render(source: str | dict) -> str:
    """An SVG drawing of a WaveDrom diagram."""
    src = parse(source)
    k = kind(src)
    if k == "signal":
        return render_signal(src)
    if k == "reg":
        return render_reg(src)
    return render_assign(src)


# ------------------------------------------------------------------ timing diagrams

LANE_H = 28      # height of a lane
AMP = 18         # high - low
SLANT = 3        # width of a transition of a 0/1/bus edge
GROUP_H = 18     # a group's title row
TICK_H = 16


def _flatten(items: list, depth: int = 0) -> list[tuple]:
    """('lane', dict, depth) and ('group', title, depth) in drawing order."""
    out: list[tuple] = []
    for it in items:
        if isinstance(it, list):
            if it and isinstance(it[0], str):
                out.append(("group", it[0], depth))
                out += _flatten(it[1:], depth + 1)
            else:
                out += _flatten(it, depth)
        elif isinstance(it, dict):
            out.append(("lane", it, depth))
    return out


def _bricks(lane: dict) -> list[str]:
    """The wave as one character per unit of time (period and phase applied)."""
    wave = str(lane.get("wave", ""))
    period = max(1, int(round(float(lane.get("period", 1)))))
    out: list[str] = []
    for ch in wave:
        out.append(ch)
        out += ["."] * (period - 1)
    phase = float(lane.get("phase", 0) or 0)
    if phase >= 1:
        out = out[int(phase):]
    return out


def _segments(bricks: list[str], data: list[str]) -> list[dict]:
    """Runs: {k: kind, a: first unit, b: end unit, label, gap units}."""
    segs: list[dict] = []
    di = 0
    for i, ch in enumerate(bricks):
        if ch in ".|" and segs:
            segs[-1]["b"] = i + 1
            if ch == "|":
                segs[-1].setdefault("gaps", []).append(i)
            if segs[-1]["k"] in "pnPN":
                segs[-1]["clock"].append(i)
            continue
        if ch in ".|":
            ch = "x"
        seg = {"k": ch, "a": i, "b": i + 1}
        if ch in DATA_FILL:
            seg["label"] = data[di] if di < len(data) else ""
            di += 1
        if ch in "pnPN":
            seg["clock"] = [i]
        segs.append(seg)
    return segs


def _level(k: str) -> str:
    """Where a brick leaves the wire: hi, lo, mid (z), or bus."""
    if k in "1hHu":
        return "hi"
    if k in "0lLd":
        return "lo"
    if k == "z":
        return "mid"
    return "bus"


def _wave_svg(segs: list[dict], x0: float, y: float, w: float, clip: int) -> list[str]:
    """The drawing of one lane: y is the top of the wave, w the width of a unit."""
    hi, lo, mid = y, y + AMP, y + AMP / 2
    out: list[str] = []
    prev = None
    for s in segs:
        a, b = s["a"], min(s["b"], clip)
        if a >= clip:
            break
        xa, xb = x0 + a * w, x0 + b * w
        k = s["k"]
        if k in "pnPN":
            for c in s["clock"]:
                if c >= clip:
                    break
                cx, half = x0 + c * w, w / 2
                up = k in "pP"
                first, second = (hi, lo) if up else (lo, hi)
                pts = [(cx, second if (c != s["a"] or prev is not None) else first),
                       (cx, first), (cx + half, first), (cx + half, second), (cx + w, second)]
                out.append(_poly(pts))
                if k in "PN":
                    ax = cx
                    ay = mid
                    d = -1 if up else 1
                    out.append(f'<path d="M{ax - 3:.1f},{ay - d * -3:.1f} L{ax:.1f},'
                               f'{ay + d * -3 - d * 3:.1f} L{ax + 3:.1f},{ay - d * -3:.1f}" '
                               f'fill="none" stroke="{INK}" stroke-width="1.2"/>')
            prev = "lo" if k in "pP" else "hi"
            continue
        lev = _level(k)
        sharp = k in "hlHL"
        sl = 0 if (sharp or prev is None) else SLANT
        if lev in ("hi", "lo", "mid"):
            ly = {"hi": hi, "lo": lo, "mid": mid}[lev]
            if prev is not None and prev != lev:
                py = {"hi": hi, "lo": lo, "mid": mid}.get(prev, mid)
                if prev == "bus":
                    out.append(_poly([(xa, hi), (xa + sl, ly)]))
                    out.append(_poly([(xa, lo), (xa + sl, ly)]))
                else:
                    out.append(_poly([(xa, py), (xa + sl, ly)]))
            dash = ' stroke-dasharray="3,2"' if k in "ud" else ""
            stroke = "#7a5af8" if k == "z" else INK
            out.append(f'<line x1="{xa + sl:.1f}" y1="{ly:.1f}" x2="{xb:.1f}" y2="{ly:.1f}" '
                       f'stroke="{stroke}" stroke-width="1.2"{dash}/>')
            if k in "HL":
                out.append(f'<path d="M{xa - 3:.1f},{mid + (3 if k == "H" else -3):.1f} '
                           f'L{xa:.1f},{mid + (-3 if k == "H" else 3):.1f} L{xa + 3:.1f},'
                           f'{mid + (3 if k == "H" else -3):.1f}" fill="none" '
                           f'stroke="{INK}" stroke-width="1.2"/>')
        else:
            ls = 0 if prev is None else SLANT
            rs = SLANT if b < clip else 0
            pts = [(xa, mid), (xa + ls, hi), (xb - rs, hi), (xb, mid), (xb - rs, lo),
                   (xa + ls, lo)]
            path = "M" + " L".join(f"{px:.1f},{py:.1f}" for px, py in pts) + " Z"
            if k == "x":
                out.append(f'<path d="{path}" fill="url(#wd-hatch)" stroke="{INK}" '
                           f'stroke-width="1"/>')
            else:
                out.append(f'<path d="{path}" fill="{DATA_FILL[k]}" stroke="{INK}" '
                           f'stroke-width="1"/>')
                label = str(s.get("label", ""))
                room = xb - xa - 2 * SLANT - 2
                if label and room > 6:
                    size = 11
                    while size > 8 and text_width(label, size) > room:
                        size -= 1
                    if text_width(label, size) > room:
                        keep = max(1, int(len(label) * room / text_width(label, size)) - 1)
                        label = label[:keep] + "…" if keep < len(label) else label
                    if text_width(label, size) <= room + 4:
                        out.append(_t((xa + xb) / 2, mid + size * 0.36, label, size))
            if prev in ("hi", "lo") and ls:
                py = hi if prev == "hi" else lo
                out.append(_poly([(xa - 0.1, py), (xa, mid)]))
        for g in s.get("gaps", []):
            gx = x0 + (g + 0.5) * w
            out.append(f'<path d="M{gx - 4:.1f},{lo + 3:.1f} L{gx:.1f},{hi - 3:.1f} '
                       f'M{gx + 1:.1f},{lo + 3:.1f} L{gx + 5:.1f},{hi - 3:.1f}" '
                       f'stroke="#ffffff" stroke-width="3"/>'
                       f'<path d="M{gx - 4:.1f},{lo + 3:.1f} L{gx:.1f},{hi - 3:.1f} '
                       f'M{gx + 1:.1f},{lo + 3:.1f} L{gx + 5:.1f},{hi - 3:.1f}" '
                       f'stroke="{INK}" stroke-width="1"/>')
        prev = lev
    return out


def _poly(pts: list[tuple[float, float]], stroke: str = INK, width: float = 1.2) -> str:
    return ('<polyline fill="none" stroke="' + stroke + f'" stroke-width="{width}" points="'
            + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) + '"/>')


def _data_list(lane: dict) -> list[str]:
    d = lane.get("data", [])
    if isinstance(d, str):
        return d.split()
    return [str(x) for x in d]


def _text_of(v) -> str:
    """head / foot text: a string, or WaveDrom's JsonML (['tspan', {...}, 'text'])."""
    if isinstance(v, list):
        return "".join(_text_of(x) for x in v if not isinstance(x, dict) and x not in (
            "tspan", "text"))
    return "" if v is None else str(v)


def render_signal(src: dict) -> str:
    rows = _flatten(src.get("signal", []))
    hscale = float((src.get("config") or {}).get("hscale", 1) or 1)
    unit = 40 * hscale
    lanes = [r for r in rows if r[0] == "lane"]
    units = max((len(_bricks(r[1])) for r in lanes), default=0)
    if not units:
        units = 1
    name_w = max([text_width(str(r[1].get("name", "")), 12) + 10 * r[2] for r in lanes]
                 + [text_width(str(r[1]), 11) + 10 * r[2] for r in rows if r[0] == "group"]
                 + [10])
    x0 = name_w + 18
    head, foot = src.get("head") or {}, src.get("foot") or {}
    # head and foot are centred on the waves; the picture widens for a long one
    text_w = max(text_width(_text_of(head.get("text")), 13) if head.get("text") else 0,
                 text_width(_text_of(foot.get("text")), 11) if foot.get("text") else 0)
    if text_w > units * unit:
        x0 += (text_w - units * unit) / 2
    y = 8
    body: list[str] = []
    if head.get("text"):
        y += 16
        body.append(_t(x0 + units * unit / 2, y, _text_of(head["text"]), 13, weight="bold"))
        y += 6
    if "tick" in head:
        y += TICK_H
        body += _ticks(head, x0, y - 4, unit, units, src)
    top = y + 4
    nodes: dict[str, tuple[float, float]] = {}
    y = top
    for kind_, item, depth in rows:
        if kind_ == "group":
            body.append(_t(8 + 10 * depth, y + 13, item, 11, "start", LABEL, "bold"))
            y += GROUP_H
            continue
        lane = item
        if "wave" not in lane:
            y += LANE_H * 0.6  # {} is a gap between lanes
            continue
        name = str(lane.get("name", ""))
        body.append(_t(x0 - 10, y + LANE_H / 2 + 4, name, 12, "end", LABEL))
        segs = _segments(_bricks(lane), _data_list(lane))
        body += _wave_svg(segs, x0, y + (LANE_H - AMP) / 2, unit, units)
        for i, ch in enumerate(str(lane.get("node", ""))):
            if ch != ".":
                nodes[ch] = (x0 + i * unit * max(1, int(lane.get("period", 1))), y + LANE_H / 2)
        y += LANE_H
    bottom = y
    grid = [f'<line x1="{x0 + i * unit:.1f}" y1="{top - 2:.1f}" x2="{x0 + i * unit:.1f}" '
            f'y2="{bottom + 2:.1f}" stroke="{GRID}" stroke-width="0.8" stroke-dasharray="2,3"/>'
            for i in range(units + 1)]
    body = grid + body
    for e in src.get("edge", []):
        body += _edge(str(e), nodes)
    y = bottom + 4
    if any(" " in str(e) for e in src.get("edge", [])):
        y += 10  # room for a marker's label
    if "tock" in foot:
        y += TICK_H
        body += _ticks(foot, x0, y - 2, unit, units, src, "tock")
    if foot.get("text"):
        y += 16
        body.append(_t(x0 + units * unit / 2, y, _text_of(foot["text"]), 11, fill="#57606a"))
    defs = ('<pattern id="wd-hatch" width="5" height="5" patternUnits="userSpaceOnUse" '
            'patternTransform="rotate(45)"><rect width="5" height="5" fill="#ffffff"/>'
            '<line x1="0" y1="0" x2="0" y2="5" stroke="#8c959f" stroke-width="1.4"/>'
            '</pattern><marker id="wd-arrow" viewBox="0 0 10 10" refX="9" refY="5" '
            'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            '<path d="M0,1 L10,5 L0,9 z" fill="#0969da"/></marker>')
    return _svg(x0 + max(units * unit, text_w if text_w > units * unit else 0) + 14 -
                (max(0, text_w - units * unit) / 2), y + 10, body, defs)


def _ticks(spec: dict, x0: float, y: float, unit: float, units: int, src: dict,
           key: str = "tick") -> list[str]:
    start = spec.get(key, 0)
    every = int(spec.get("every", 1) or 1)
    labels: list[str]
    if isinstance(start, str) and not start.lstrip("-").isdigit():
        labels = start.split()
    else:
        s = int(start)
        labels = [str(s + i) for i in range(units + 1)]
    out = []
    period = 1
    lanes = [r[1] for r in _flatten(src.get("signal", [])) if r[0] == "lane"]
    if lanes and all(int(lane.get("period", 1) or 1) == int(lanes[0].get("period", 1) or 1)
                     for lane in lanes):
        period = 1
    for i in range(0, units + 1, every * period):
        n = i // max(period, 1)
        if n < len(labels):
            out.append(_t(x0 + i * unit + unit / 2, y, labels[n], 10, fill="#8c959f"))
    return out


def _edge(spec: str, nodes: dict) -> list[str]:
    head, _, label = spec.partition(" ")
    if len(head) < 3 or head[0] not in nodes or head[-1] not in nodes:
        return []
    shape = head[1:-1]
    (ax, ay), (bx, by) = nodes[head[0]], nodes[head[-1]]
    colour = "#0969da"
    marks = ""
    if shape.endswith(">"):
        marks += ' marker-end="url(#wd-arrow)"'
    if shape.startswith("<"):
        marks += ' marker-start="url(#wd-arrow)"'
    core = shape.strip("<>")
    if "~" in core:
        mx = (ax + bx) / 2
        d = f"M{ax:.1f},{ay:.1f} C{mx:.1f},{ay:.1f} {mx:.1f},{by:.1f} {bx:.1f},{by:.1f}"
    elif core in ("-|", "|"):
        d = f"M{ax:.1f},{ay:.1f} L{bx:.1f},{ay:.1f} L{bx:.1f},{by:.1f}"
    elif core == "|-":
        d = f"M{ax:.1f},{ay:.1f} L{ax:.1f},{by:.1f} L{bx:.1f},{by:.1f}"
    elif core == "-|-":
        mx = (ax + bx) / 2
        d = f"M{ax:.1f},{ay:.1f} L{mx:.1f},{ay:.1f} L{mx:.1f},{by:.1f} L{bx:.1f},{by:.1f}"
    else:
        d = f"M{ax:.1f},{ay:.1f} L{bx:.1f},{by:.1f}"
    out = [f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="1.3"{marks}/>']
    if label:
        lx, ly = (ax + bx) / 2, (ay + by) / 2
        if abs(ax - bx) < 1:  # a vertical marker: the label below its lower end
            ly = max(ay, by) + LANE_H / 2 + 8
        w = text_width(label, 10) + 6
        out.append(f'<rect x="{lx - w / 2:.1f}" y="{ly - 8:.1f}" width="{w:.1f}" height="12" '
                   f'rx="2" fill="#ffffff" fill-opacity="0.9"/>')
        out.append(_t(lx, ly + 1.5, label, 10, fill=colour))
    return out


# ------------------------------------------------------------------ bit fields

def render_reg(src: dict) -> str:
    fields = src.get("reg", [])
    cfg = src.get("config") or {}
    total = int(cfg.get("bits") or sum(int(f.get("bits", 1)) for f in fields) or 1)
    lanes = max(1, int(cfg.get("lanes", 1) or 1))
    per = math.ceil(total / lanes)
    hspace = float(cfg.get("hspace", 0) or 0) or max(320, min(900, per * 34))
    cell = (hspace - 20) / per
    fs = float(cfg.get("fontsize", 12) or 12)
    attr_lines = max([len(f["attr"]) if isinstance(f.get("attr"), list) else
                      (1 if f.get("attr") is not None else 0) for f in fields] + [0])
    box_h = 30
    lane_h = 18 + box_h + attr_lines * (fs + 2) + 12
    body: list[str] = []
    rowlabels = [str(x) for x in (cfg.get("rowlabels") or [])]  # hdl-scope's: the rows' names
    label_w = max([text_width(x, fs - 1) for x in rowlabels] + [0])
    label_w = label_w + 14 if label_w else 0
    # place the fields: (lsb, msb, field)
    placed = []
    pos = 0
    for f in fields:
        n = int(f.get("bits", 1))
        placed.append((pos, pos + n - 1, f))
        pos += n
    for lane in range(lanes):
        lsb0 = (lanes - 1 - lane) * per  # the most significant lane on top
        msb0 = min(total, lsb0 + per) - 1
        top = 8 + lane * lane_h + 16
        left = 10 + label_w
        for j, text in enumerate(rowlabels):
            ly = top + box_h / 2 + fs * 0.35 if j == 0 else top + box_h + j * (fs + 2)
            body.append(_t(left - 8, ly, text, fs - 1, "end", LABEL))

        def bx(bit: int, lsb0: int = lsb0, msb0: int = msb0, left: float = left) -> float:
            return left + (msb0 - bit) * cell  # the left edge of a bit's cell

        width = (msb0 - lsb0 + 1) * cell
        body.append(f'<rect x="{left:.1f}" y="{top:.1f}" width="{width:.1f}" '
                    f'height="{box_h}" fill="#ffffff" stroke="{INK}" stroke-width="1.2"/>')
        for lo, hi, f in placed:
            a, b = max(lo, lsb0), min(hi, msb0)
            if a > b:
                continue
            x1, x2 = bx(b), bx(a) + cell
            typ = f.get("type")
            name = f.get("name")
            fill = REG_FILL.get(int(typ), "#ffffff") if isinstance(typ, (int, float)) else (
                REG_FILL[1] if name is None and f.get("attr") is None else "#ffffff")
            body.append(f'<rect x="{x1:.1f}" y="{top:.1f}" width="{x2 - x1:.1f}" '
                        f'height="{box_h}" fill="{fill}" stroke="{INK}" stroke-width="1.2"/>')
            for k in range(a + 1, b + 1):  # bit ticks
                tx = bx(k) + cell
                body.append(f'<line x1="{tx:.1f}" y1="{top:.1f}" x2="{tx:.1f}" '
                            f'y2="{top + 4:.1f}" stroke="{INK}" stroke-width="0.8"/>'
                            f'<line x1="{tx:.1f}" y1="{top + box_h - 4:.1f}" x2="{tx:.1f}" '
                            f'y2="{top + box_h:.1f}" stroke="{INK}" stroke-width="0.8"/>')
            # bit numbers above the edges of the field
            body.append(_t(bx(a) + cell / 2, top - 4, str(a), 10, fill="#57606a"))
            if b != a:
                body.append(_t(bx(b) + cell / 2, top - 4, str(b), 10, fill="#57606a"))
            mid = top + box_h / 2 + fs * 0.35
            if isinstance(name, (int, float)) and not isinstance(name, bool):
                v = int(name)
                for k in range(a, b + 1):
                    body.append(_t(bx(k) + cell / 2, mid, str((v >> (k - lo)) & 1), fs,
                                   family=MONO))
            elif name is not None:
                label = str(name)
                room = x2 - x1 - 4
                size = fs
                while size > 7 and text_width(label, size) > room:
                    size -= 1
                if text_width(label, size) > room:
                    label = label[:max(1, int(len(label) * room / text_width(label, size)))]
                body.append(_t((x1 + x2) / 2, mid, label, size))
            attrs = f.get("attr")
            if attrs is None:
                continue
            if not isinstance(attrs, list):
                attrs = [attrs]
            for j, at in enumerate(attrs):
                ay = top + box_h + (j + 1) * (fs + 2)
                if isinstance(at, (int, float)) and not isinstance(at, bool):
                    v = int(at)
                    for k in range(a, b + 1):
                        body.append(_t(bx(k) + cell / 2, ay, str((v >> (k - lo)) & 1),
                                       fs - 1, family=MONO, fill="#57606a"))
                else:
                    label = str(at)
                    room = x2 - x1 + 6
                    size = fs - 1
                    while size > 7 and text_width(label, size) > room:
                        size -= 1
                    body.append(_t((x1 + x2) / 2, ay, label, size, fill="#57606a"))
    return _svg(hspace + 10 + label_w, 8 + lanes * lane_h + 4, body)


# ------------------------------------------------------------------ logic schematics

GATES = {"&": "and", "|": "or", "^": "xor", "~&": "nand", "~|": "nor", "~^": "xnor",
         "^~": "xnor", "~": "not", "!": "not", "=": "buf", "AND": "and", "OR": "or",
         "XOR": "xor", "NAND": "nand", "NOR": "nor", "XNOR": "xnor", "NOT": "not",
         "BUF": "buf"}
ROW = 22        # height of a leaf
COL = 34        # horizontal room for wires between columns
GATE_W = 36


class _Node:
    __slots__ = ("op", "kids", "label", "rows", "y", "x", "w", "h", "col")

    def __init__(self, op: str | None, kids: list, label: str = ""):
        self.op, self.kids, self.label = op, kids, label
        self.rows = 1
        self.y = self.x = self.w = self.h = 0.0
        self.col = 0


def _tree(t) -> _Node:
    if isinstance(t, list) and t:
        op = str(t[0])
        kids = [_tree(k) for k in t[1:]]
        return _Node(op, kids)
    return _Node(None, [], str(t))


def _box_w(op: str) -> float:
    if op.startswith("DFF") or op.startswith("FF"):
        return 46
    if op in GATES:
        return GATE_W
    return max(GATE_W, text_width(op, 10) + 14)


def _layout(n: _Node, col: int) -> int:
    """Rows taken by a subtree; col counts columns from the output (0) leftwards."""
    n.col = col
    if n.op is None:
        n.rows = 1
        return 1
    rows = sum(_layout(k, col + 1) for k in n.kids)
    n.rows = max(rows, 2 if len(n.kids) > 1 else 1)
    return n.rows


def _depth(n: _Node) -> int:
    return 0 if n.op is None else 1 + max((_depth(k) for k in n.kids), default=0)


def _domain_colours(src: dict) -> dict[str, str]:
    cfg = (src.get("config") or {}).get("domains") or {}
    out = dict(cfg)
    seen: list[str] = []

    def walk(t):
        if isinstance(t, list) and t:
            op = str(t[0])
            if op.startswith("DFF") or op.startswith("FF"):
                clk = op.partition(" ")[2] or "clk"
                if clk not in seen:
                    seen.append(clk)
            for k in t[1:]:
                walk(k)
    for item in src.get("assign", []):
        if isinstance(item, list) and len(item) == 2:
            walk(item[1])
    for i, clk in enumerate(c for c in seen if c not in out):
        out[clk] = DOMAIN_FILL[i % len(DOMAIN_FILL)]
    return out


def render_assign(src: dict) -> str:
    items = [a for a in src.get("assign", []) if isinstance(a, list) and len(a) == 2]
    if not items:
        raise WaveDromError("assign needs [output, tree] pairs")
    colours = _domain_colours(src)
    flop_out: dict[str, str] = {}  # outputs of flip-flops: their clock, to colour the leaves
    for out_name, t in items:
        if isinstance(t, list) and t and (str(t[0]).startswith("DFF")
                                          or str(t[0]).startswith("FF")):
            flop_out[str(out_name).split(" [")[0]] = str(t[0]).partition(" ")[2] or "clk"
    trees = []
    leaf_w = 0.0
    max_depth = 0
    for out_name, t in items:
        root = _tree(t)
        _layout(root, 0)
        trees.append((str(out_name), root))
        max_depth = max(max_depth, _depth(root))

        def leaves(n: _Node):
            if n.op is None:
                yield n
            for k in n.kids:
                yield from leaves(k)
        for leaf in leaves(root):
            leaf_w = max(leaf_w, text_width(leaf.label, 11))
    col_w = [0.0] * (max_depth + 1)
    for _, root in trees:
        stack = [root]
        while stack:
            n = stack.pop()
            if n.op is not None:
                col_w[n.col] = max(col_w[n.col], _box_w(n.op))
                stack += n.kids
    out_w = max(text_width(o, 11) for o, _ in trees) + 16
    left = leaf_w + 22
    # x of each column's boxes (column 0 is the rightmost)
    xs = [0.0] * (max_depth + 1)
    x = left + COL
    for c in range(max_depth, -1, -1):
        xs[c] = x
        x += col_w[c] + COL
    width = x + out_w - COL + 28
    legend_h = 22 if colours else 0
    body: list[str] = []
    y = 10.0 + legend_h

    def place(n: _Node, top: float) -> None:
        if n.op is None:
            n.y = top + ROW / 2
            return
        t = top
        for k in n.kids:
            place(k, t)
            t += k.rows * ROW
        if not n.kids:
            n.y = top + n.rows * ROW / 2
        else:
            n.y = (n.kids[0].y + n.kids[-1].y) / 2
        n.w = col_w[n.col] if n.op in GATES else _box_w(n.op)
        n.h = max(26.0, 14.0 * len(n.kids) + 6)
        n.x = xs[n.col] + (col_w[n.col] - n.w)  # right aligned in its column

    def draw(n: _Node) -> tuple[float, float]:
        """Draws a subtree; returns where its output is."""
        if n.op is None:
            clk = flop_out.get(n.label) or flop_out.get(n.label.split("[")[0])
            fill = LABEL if not clk else "#9a3412"
            body.append(_t(left - 6, n.y + 4, n.label, 11, "end", fill))
            if clk and clk in colours:
                w = text_width(n.label, 11) + 8
                body.insert(0, f'<rect x="{left - 10 - w + 4:.1f}" y="{n.y - 8:.1f}" '
                               f'width="{w:.1f}" height="15" rx="3" fill="{colours[clk]}"/>')
            body.append(f'<circle cx="{left - 2:.1f}" cy="{n.y:.1f}" r="1.8" fill="{INK}"/>')
            return left - 2, n.y
        outs = [draw(k) for k in n.kids]
        pins = _pins(n)
        for (ox, oy), (px, py) in zip(outs, pins, strict=False):
            mx = px - 8 - (abs(oy - py) > 0.5) * 4
            pts = [(ox, oy), (mx, oy), (mx, py), (px, py)] if abs(oy - py) > 0.5 else \
                [(ox, oy), (px, py)]
            body.append(_poly(pts, INK, 1))
        body.append(_gate(n, colours))
        return n.x + n.w, n.y

    for out_name, root in trees:
        place(root, y)
        ox, oy = draw(root)
        end = width - out_w - 12
        body.append(_poly([(ox, oy), (end, oy)], INK, 1))
        body.append(f'<circle cx="{end:.1f}" cy="{oy:.1f}" r="1.8" fill="{INK}"/>')
        body.append(_t(end + 6, oy + 4, out_name, 11, "start", INK, "bold"))
        y += root.rows * ROW + 24
    if colours:
        lx = 10.0
        for clk, fill in colours.items():
            body.append(f'<rect x="{lx:.1f}" y="8" width="14" height="12" rx="2" '
                        f'fill="{fill}" stroke="{INK}" stroke-width="0.8"/>')
            body.append(_t(lx + 18, 18, f"clock {clk}", 10, "start", "#57606a"))
            lx += 18 + text_width(f"clock {clk}", 10) + 18
    return _svg(width, y - 6, body)


def _pins(n: _Node) -> list[tuple[float, float]]:
    k = len(n.kids)
    if n.op.startswith("DFF") or n.op.startswith("FF"):
        # D at the top, the rest (an enable) below; the clock comes from the label
        ys = [n.y - n.h / 2 + 9 + i * 13 for i in range(k)]
        return [(n.x, yy) for yy in ys]
    gap = n.h / (k + 1)
    ys = [n.y - n.h / 2 + gap * (i + 1) for i in range(k)]
    g = GATES.get(n.op)
    inset = 0.0
    if g in ("or", "nor", "xor", "xnor"):
        inset = 6.0
    return [(n.x + inset, yy) for yy in ys]


def _gate(n: _Node, colours: dict) -> str:
    x, y, w, h = n.x, n.y - n.h / 2, n.w, n.h
    g = GATES.get(n.op)
    bubble = g in ("nand", "nor", "xnor", "not")
    bw = w - (6 if bubble else 0)
    st = f'stroke="{INK}" stroke-width="1.3"'
    fill = 'fill="#ffffff"'
    out = []
    if g in ("and", "nand"):
        r = h / 2
        out.append(f'<path d="M{x:.1f},{y:.1f} L{x + bw - r:.1f},{y:.1f} A{r:.1f},{r:.1f} 0 0 1 '
                   f'{x + bw - r:.1f},{y + h:.1f} L{x:.1f},{y + h:.1f} Z" {fill} {st}/>')
    elif g in ("or", "nor", "xor", "xnor"):
        out.append(f'<path d="M{x:.1f},{y:.1f} Q{x + bw * 0.6:.1f},{y:.1f} {x + bw:.1f},'
                   f'{y + h / 2:.1f} Q{x + bw * 0.6:.1f},{y + h:.1f} {x:.1f},{y + h:.1f} '
                   f'Q{x + 9:.1f},{y + h / 2:.1f} {x:.1f},{y:.1f} Z" {fill} {st}/>')
        if g in ("xor", "xnor"):
            out.append(f'<path d="M{x - 5:.1f},{y:.1f} Q{x + 4:.1f},{y + h / 2:.1f} '
                       f'{x - 5:.1f},{y + h:.1f}" fill="none" {st}/>')
    elif g in ("not", "buf"):
        out.append(f'<path d="M{x:.1f},{y + 2:.1f} L{x + bw:.1f},{y + h / 2:.1f} L{x:.1f},'
                   f'{y + h - 2:.1f} Z" {fill} {st}/>')
    elif n.op.startswith("DFF") or n.op.startswith("FF"):
        clk = n.op.partition(" ")[2] or "clk"
        out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="2" '
                   f'fill="{colours.get(clk, "#ffffff")}" {st}/>')
        out.append(f'<path d="M{x:.1f},{y + h - 12:.1f} L{x + 7:.1f},{y + h - 8:.1f} '
                   f'L{x:.1f},{y + h - 4:.1f}" fill="none" stroke="{INK}" stroke-width="1"/>')
        out.append(_t(x + 4, y + 12, "D", 8, "start", "#57606a"))
        out.append(_t(x + w - 4, n.y + 3, "Q", 8, "end", "#57606a"))
        if len(n.kids) > 1:
            out.append(_t(x + 4, y + 25, "EN", 8, "start", "#57606a"))
        out.append(_t(x + w / 2, y + h + 11, clk, 9, fill="#57606a"))
        return "".join(out)
    else:
        out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="3" '
                   f'{fill} {st}/>')
        out.append(_t(x + w / 2, n.y + 3.5, n.op, 10, family=MONO))
    if bubble:
        out.append(f'<circle cx="{x + bw + 3:.1f}" cy="{n.y:.1f}" r="3" {fill} {st}/>')
    return "".join(out)
