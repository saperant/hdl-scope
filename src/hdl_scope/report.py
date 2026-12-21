"""`hdl-scope report`: a Markdown write-up of a bug, with live diagrams, to HTML or PDF.

The Markdown is ordinary Markdown with two kinds of fenced block:

    ```wavedrom                      WaveJSON, drawn as a figure
    { signal: [ { name: "clk", wave: "p...." } ] }
    ```

    ```hdl-scope                     hdl-scope commands, run when the report is made
    wave export state_q acc_q @4..14 --marker @11 --wavedrom -
    wave why acc_q @11
    ```

A command whose output is a WaveDrom diagram (`--wavedrom -`) becomes a figure; any other
command's output is shown as it printed, under the command. The commands run in the folder
of the Markdown file (or --cwd), so they find the indexes there. Options after the fence's
language: `caption="..."` (the figure's caption), `hide` (the output without the command
line), `source` (also print the WaveJSON).

A front matter block sets the title page:

    ---
    title: acc_q loses bit 1 on item 7
    subtitle: regression between two runs
    author: CI triage bot
    date: 2026-12-21
    status: open
    severity: high
    design: rtl/top.sv
    ---

PDF: with WeasyPrint (`pip install 'hdl-scope[pdf]'`) or else a Chrome / Chromium found on
the machine (`--browser PATH` names one). `.html` writes one self-contained page.
"""

from __future__ import annotations

import contextlib
import datetime
import html
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from . import __version__, wavedrom

FENCE = re.compile(r"^(?P<indent> {0,3})(?P<fence>`{3,}|~{3,})(?P<info>[^\n`]*)\n"
                   r"(?P<body>.*?)\n(?P=indent)(?P=fence)[ \t]*$", re.S | re.M)


class ReportError(Exception):
    pass


# ------------------------------------------------------------------ parsing the source

def front_matter(text: str) -> tuple[dict, str]:
    """`---` key: value lines `---` at the top: the metadata and the rest."""
    m = re.match(r"^---[ \t]*\n(.*?)\n---[ \t]*\n", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition(":")
            meta[k.strip().lower()] = v.strip().strip("\"'")
    return meta, text[m.end():]


def _options(info: str) -> tuple[str, dict]:
    parts = shlex.split(info.strip()) if info.strip() else [""]
    lang, opts = parts[0].lower(), {}
    for p in parts[1:]:
        k, eq, v = p.partition("=")
        opts[k.lower()] = v if eq else True
    return lang, opts


def run_command(line: str, cwd: str) -> tuple[int, str, str]:
    """One hdl-scope command line, in process: exit status, stdout, stderr."""
    from . import cli

    argv = shlex.split(line)
    if argv and argv[0] in ("hdl-scope", "$"):
        argv = argv[1:]
    if argv and argv[0] == "hdl-scope":
        argv = argv[1:]
    if argv and argv[0] in ("slang-scope", "vhdl-scope", "wave-scope"):
        argv[0] = {"slang-scope": "sv", "vhdl-scope": "vhdl", "wave-scope": "wave"}[argv[0]]
    if argv and argv[0] == "report":
        return 2, "", "a report cannot run `report`"
    out, err = io.StringIO(), io.StringIO()
    here = os.getcwd()
    try:
        os.chdir(cwd)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.run(argv)
            except SystemExit as e:  # argparse
                code = e.code if isinstance(e.code, int) else 2
            except Exception as e:  # a crash is a failed block, not a failed report
                print(f"{type(e).__name__}: {e}", file=sys.stderr)
                code = 1
    finally:
        os.chdir(here)
    return code or 0, out.getvalue(), err.getvalue()


def _figure(svg: str, caption: str | None, source: dict | None = None) -> str:
    cap = f"<figcaption>{html.escape(caption)}</figcaption>" if caption else ""
    src = ""
    if source is not None:
        src = ('<details class="wavejson"><summary>WaveJSON</summary><pre><code>'
               + html.escape(json.dumps(source, indent=1)) + "</code></pre></details>")
    return f'<figure class="diagram">{svg}{cap}{src}</figure>'


class Blocks:
    """Fenced blocks turned into HTML, kept aside while Markdown converts the rest."""

    def __init__(self, cwd: str, strict: bool):
        self.cwd, self.strict = cwd, strict
        self.html: list[str] = []
        self.errors: list[str] = []
        self.figures = 0

    def keep(self, fragment: str) -> str:
        self.html.append(fragment)
        return f"\n\n<div>HDLSCOPEBLOCK{len(self.html) - 1}</div>\n\n"

    def __call__(self, m: re.Match) -> str:
        lang, opts = _options(m.group("info"))
        body = m.group("body")
        if lang == "wavedrom":
            try:
                src = wavedrom.parse(body)
                svg = wavedrom.render(src)
            except (wavedrom.WaveDromError, KeyError, ValueError, TypeError) as e:
                return self.keep(self.error(f"wavedrom block: {e}", body))
            self.figures += 1
            return self.keep(_figure(svg, opts.get("caption"),
                                     src if opts.get("source") else None))
        if lang in ("hdl-scope", "hdlscope", "hdl_scope"):
            return self.keep(self.commands(body, opts))
        return m.group(0)

    def error(self, text: str, body: str = "") -> str:
        self.errors.append(text)
        return (f'<div class="error"><strong>{html.escape(text)}</strong>'
                + (f"<pre>{html.escape(body)}</pre>" if body else "") + "</div>")

    def commands(self, body: str, opts: dict) -> str:
        parts = []
        for raw in body.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            code, out, err = run_command(line, self.cwd)
            shown = "hdl-scope " + re.sub(r"^(\$\s*)?(hdl-scope\s+)?", "", line)
            if code not in (0, 3):
                parts.append(self.error(f"`{shown}` failed (exit {code})",
                                        (err or out).strip()))
                continue
            text = out.strip()
            diagram = None
            if text.startswith("{"):
                try:
                    doc = json.loads(text)
                    if isinstance(doc, dict) and any(k in doc for k in
                                                     ("signal", "reg", "assign")):
                        diagram = doc
                except json.JSONDecodeError:
                    pass
            if diagram is not None:
                self.figures += 1
                caption = opts.get("caption")
                if not caption and not opts.get("hide"):
                    caption = shown.replace(" --wavedrom -", "")
                parts.append(_figure(wavedrom.render(diagram), caption,
                                     diagram if opts.get("source") else None))
                continue
            cmd = "" if opts.get("hide") else \
                f'<div class="cmd">$ {html.escape(shown)}</div>'
            parts.append(f'<div class="run">{cmd}<pre class="out">{html.escape(text)}</pre>'
                         "</div>")
        return "\n".join(parts)


# ------------------------------------------------------------------ HTML

CSS = """
@page { size: A4; margin: 18mm 16mm 20mm 16mm;
  @bottom-left { content: string(doctitle); font: 8pt Helvetica, Arial, sans-serif;
                 color: #6e7781; }
  @bottom-right { content: "page " counter(page) " of " counter(pages);
                  font: 8pt Helvetica, Arial, sans-serif; color: #6e7781; } }
html { font-family: "Source Serif 4", Charter, Georgia, "DejaVu Serif", serif;
       font-size: 10.5pt; line-height: 1.45; color: #1f2328; }
body { margin: 0 auto; max-width: 820px; padding: 0 4px; }
h1, h2, h3, h4, .meta, figcaption, table, .cmd, .badge, footer {
  font-family: Helvetica, Arial, "DejaVu Sans", sans-serif; }
header.title { border-bottom: 2px solid #1f2328; margin-bottom: 18px; padding-bottom: 10px; }
header.title h1 { font-size: 21pt; margin: 0 0 4px 0; line-height: 1.2;
                  string-set: doctitle content(); }
header.title .subtitle { font-size: 12pt; color: #57606a; margin: 0 0 10px 0; }
.meta { display: flex; flex-wrap: wrap; gap: 4px 18px; font-size: 8.5pt; color: #57606a; }
.meta b { color: #1f2328; font-weight: 600; }
.badge { display: inline-block; padding: 1px 7px; border-radius: 9px; font-size: 8pt;
         font-weight: 700; text-transform: uppercase; letter-spacing: .04em;
         color: #fff; background: #57606a; }
.badge.critical, .badge.high, .badge.open, .badge.fail, .badge.failed { background: #cf222e; }
.badge.medium, .badge.investigating { background: #bc4c00; }
.badge.low, .badge.fixed, .badge.closed, .badge.pass, .badge.resolved { background: #1a7f37; }
h1 { font-size: 16pt; } h2 { font-size: 13pt; margin-top: 22px;
  border-bottom: 1px solid #d0d7de; padding-bottom: 3px; } h3 { font-size: 11pt; }
h2, h3 { page-break-after: avoid; break-after: avoid; }
p, li { orphans: 3; widows: 3; }
code { font-family: Menlo, Consolas, "DejaVu Sans Mono", monospace; font-size: 8.8pt;
       background: #f6f8fa; padding: 0 3px; border-radius: 3px; }
pre { font-family: Menlo, Consolas, "DejaVu Sans Mono", monospace; font-size: 8pt;
      line-height: 1.35; background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 5px;
      padding: 8px 10px; white-space: pre-wrap; word-break: break-all; }
pre code { background: none; padding: 0; font-size: inherit; }
.run { break-inside: avoid; page-break-inside: avoid; margin: 10px 0; }
.run .cmd { font-family: Menlo, Consolas, "DejaVu Sans Mono", monospace; font-size: 8pt;
            color: #fff; background: #24292f; border-radius: 5px 5px 0 0;
            padding: 4px 10px; }
.run pre.out { margin-top: 0; border-radius: 0 0 5px 5px; }
figure.diagram { margin: 14px 0; text-align: center; break-inside: avoid;
                 page-break-inside: avoid; }
figure.diagram svg { max-width: 100%; height: auto; }
figcaption { font-size: 8.5pt; color: #57606a; margin-top: 4px; }
details.wavejson { text-align: left; font-size: 8pt; }
table { border-collapse: collapse; font-size: 9pt; margin: 10px 0; }
th, td { border: 1px solid #d0d7de; padding: 3px 8px; text-align: left; vertical-align: top; }
th { background: #f6f8fa; }
blockquote { margin: 10px 0; padding: 4px 12px; border-left: 4px solid #0969da;
             background: #f1f8ff; color: #1f2328; }
.error { border: 1px solid #cf222e; background: #fff0f0; padding: 6px 10px;
         border-radius: 5px; margin: 10px 0; font-size: 9pt; }
footer { margin-top: 28px; border-top: 1px solid #d0d7de; padding-top: 6px;
         font-size: 8pt; color: #6e7781; }
a { color: #0969da; text-decoration: none; }
"""


def _markdown(text: str) -> str:
    try:
        import markdown
    except ImportError as e:  # a dependency of hdl-scope; only a broken install lacks it
        raise ReportError("the report needs the markdown package: pip install markdown") \
            from e
    return markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists",
                                               "toc", "attr_list"])


def _title(meta: dict) -> str:
    if not meta.get("title"):
        return ""
    sub = (f'<p class="subtitle">{html.escape(meta["subtitle"])}</p>'
           if meta.get("subtitle") else "")
    items = []
    for key in ("status", "severity"):
        if meta.get(key):
            cls = re.sub(r"\W+", "-", meta[key].lower())
            items.append(f'<span>{key} <span class="badge {cls}">'
                         f"{html.escape(meta[key])}</span></span>")
    for key in ("date", "author", "design", "trace", "commit", "test"):
        if meta.get(key):
            items.append(f"<span>{key} <b>{html.escape(meta[key])}</b></span>")
    return (f'<header class="title"><h1>{html.escape(meta["title"])}</h1>{sub}'
            f'<div class="meta">{"".join(items)}</div></header>')


def to_html(source: str, cwd: str, strict: bool = False) -> tuple[str, Blocks, dict]:
    meta, body = front_matter(source)
    blocks = Blocks(cwd, strict)
    body = FENCE.sub(blocks, body)
    content = _markdown(body)
    content = re.sub(r"<div>HDLSCOPEBLOCK(\d+)</div>",
                     lambda m: blocks.html[int(m.group(1))], content)
    content = re.sub(r"<p>\s*HDLSCOPEBLOCK(\d+)\s*</p>",
                     lambda m: blocks.html[int(m.group(1))], content)
    title = meta.get("title") or (re.search(r"<h1[^>]*>(.*?)</h1>", content) or [None, ""])[1]
    title = re.sub(r"<[^>]+>", "", title or "hdl-scope report")
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    doc = (f"<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
           f"<title>{html.escape(title)}</title>"
           f'<meta name="generator" content="hdl-scope {__version__}">'
           f"<style>{CSS}</style></head><body>"
           f'<span style="string-set: doctitle \'{html.escape(title)}\'"></span>'
           f"{_title(meta)}{content}"
           f"<footer>Made with hdl-scope {__version__} report on {stamp}: every diagram and "
           f"listing was produced from the design and trace indexes when this was made."
           f"</footer></body></html>")
    return doc, blocks, meta


# ------------------------------------------------------------------ PDF

BROWSERS = ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable",
            "chrome", "msedge", "microsoft-edge",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/opt/pw-browsers/chromium/chrome-linux/chrome"]


def find_browser(name: str | None = None) -> str | None:
    if name:
        return shutil.which(name) or (name if os.path.exists(name) else None)
    for b in BROWSERS:
        hit = shutil.which(b) or (b if os.path.isabs(b) and os.path.exists(b) else None)
        if hit:
            return hit
    root = "/opt/pw-browsers"
    if os.path.isdir(root):  # Playwright's own Chromium
        for d in sorted(os.listdir(root), reverse=True):
            for exe in ("chrome-linux/chrome", "chrome-linux64/chrome"):
                p = os.path.join(root, d, exe)
                if d.startswith("chromium-") and os.path.exists(p):
                    return p
    return None


def to_pdf(doc: str, out: str, base: str, engine: str = "auto",
           browser: str | None = None) -> str:
    """Writes the PDF; returns the engine that made it."""
    if engine in ("auto", "weasyprint"):
        try:
            import weasyprint  # type: ignore
        except Exception as e:  # not installed, or its system libraries are missing
            if engine == "weasyprint":
                raise ReportError(f"WeasyPrint cannot be loaded: {e}") from e
        else:
            weasyprint.HTML(string=doc, base_url=base).write_pdf(out)
            return "weasyprint"
    exe = find_browser(browser)
    if exe is None:
        raise ReportError("no PDF engine: `pip install 'hdl-scope[pdf]'` (WeasyPrint), or "
                          "install Chrome / Chromium (or name one: --browser PATH); "
                          "or write .html instead")
    with tempfile.TemporaryDirectory() as tmp:
        page = os.path.join(tmp, "report.html")
        with open(page, "w") as f:
            f.write(doc.replace("<head>", f'<head><base href="file://{base}/">', 1))
        cmd = [exe, "--headless", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
               f"--user-data-dir={os.path.join(tmp, 'profile')}",
               f"--print-to-pdf={os.path.abspath(out)}", "file://" + page]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if not os.path.exists(out):
            raise ReportError(f"{exe} wrote no PDF: {res.stderr.strip()[-400:]}")
    return os.path.basename(exe)


# ------------------------------------------------------------------ command

USAGE = """usage: hdl-scope report REPORT.md [-o OUT.pdf|OUT.html] [--cwd DIR] [--strict]
                         [--engine auto|weasyprint|chrome] [--browser PATH]

Makes a report from Markdown: ```wavedrom blocks are drawn, ```hdl-scope blocks run their
commands (one per line) and show the output, a diagram for --wavedrom -. Default output:
REPORT.pdf beside the Markdown. --strict fails when a block fails."""


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="hdl-scope report", usage=USAGE.split("\n\n")[0],
                                description=USAGE.split("\n\n", 1)[1])
    p.add_argument("source", help="the Markdown file (- reads stdin)")
    p.add_argument("-o", "--out", help="OUT.pdf or OUT.html (default: SOURCE.pdf)")
    p.add_argument("--cwd", help="where the commands run (default: the Markdown's folder)")
    p.add_argument("--strict", action="store_true", help="exit 1 when a block fails")
    p.add_argument("--engine", choices=["auto", "weasyprint", "chrome"], default="auto")
    p.add_argument("--browser", help="the Chrome / Chromium to print with")
    a = p.parse_args(argv)
    if a.source == "-":
        text, folder = sys.stdin.read(), os.getcwd()
        out = a.out or "report.pdf"
    else:
        try:
            with open(a.source, encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            print(f"hdl-scope report: {e}", file=sys.stderr)
            return 1
        folder = os.path.dirname(os.path.abspath(a.source))
        out = a.out or os.path.splitext(a.source)[0] + ".pdf"
    cwd = os.path.abspath(a.cwd) if a.cwd else folder
    try:
        doc, blocks, _ = to_html(text, cwd, a.strict)
        if out.lower().endswith((".html", ".htm")):
            with open(out, "w", encoding="utf-8") as f:
                f.write(doc)
            engine = "html"
        else:
            engine = to_pdf(doc, out, folder, "auto" if a.engine == "auto" else
                            ("weasyprint" if a.engine == "weasyprint" else "chrome"),
                            a.browser)
    except ReportError as e:
        print(f"hdl-scope report: {e}", file=sys.stderr)
        return 1
    print(f"wrote {out}: {blocks.figures} diagrams" + (f" (with {engine})"
                                                         if engine != "html" else ""))
    for err in blocks.errors:
        print(f"hdl-scope report: warning: {err}", file=sys.stderr)
    return 1 if a.strict and blocks.errors else 0
