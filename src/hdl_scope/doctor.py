"""`hdl-scope doctor`: what this install can do, what is missing, and how to add it; and
`hdl-scope skill`: the agent skill that ships with the package.

    hdl-scope doctor                  # frontends, trace reading, PDF reports, indexes here
    hdl-scope skill                   # print SKILL.md (the guide for an agent)
    hdl-scope skill --install [DIR]   # write it to DIR/hdl-scope/SKILL.md
                                      # (default ~/.claude/skills)
"""

from __future__ import annotations

import importlib
import importlib.metadata as md
import os
import shutil
import subprocess
import sys
from importlib import resources

from . import __version__


def _dist(name: str) -> str | None:
    try:
        return md.version(name)
    except md.PackageNotFoundError:
        return None


def _tool(name: str, *args: str) -> str | None:
    exe = shutil.which(name)
    if exe is None:
        return None
    try:
        out = subprocess.run([exe, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return exe
    first = (out.stdout or out.stderr).strip().splitlines()
    return first[0] if first else exe


def _ghdl() -> tuple[bool, str]:
    """Whether a VHDL index can be built: pyGHDL importable and its libghdl loads."""
    try:
        importlib.import_module("pyGHDL")
    except ImportError:
        return False, "pyGHDL is not installed (not on PyPI: https://github.com/saperant/hdl-scope/blob/main/docs/vhdl.md#install)"
    try:
        from .vhdl import ghdl
        return True, f"pyGHDL {ghdl.version()}, libghdl loads"
    except Exception as e:  # libghdl of another build, or not found
        return False, f"pyGHDL is installed but libghdl does not load: {e}"


def _nearest(name: str) -> str | None:
    d = os.getcwd()
    while True:
        cand = os.path.join(d, name)
        if os.path.exists(cand):
            return os.path.relpath(cand)
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def checks() -> list[tuple[str, bool | None, str]]:
    """(what, ok, detail) rows; ok None: optional and not there."""
    rows: list[tuple[str, bool | None, str]] = []
    rows.append(("hdl-scope", True, f"{__version__} on Python {sys.version.split()[0]}"))
    v = _dist("pyslang")
    rows.append(("SystemVerilog (pyslang)", v is not None,
                 f"pyslang {v}" if v else "pyslang is missing: pip install pyslang"))
    ok, detail = _ghdl()
    rows.append(("VHDL (GHDL)", ok if ok else None, detail))
    g = _tool("ghdl", "--version")
    rows.append(("ghdl on PATH", True if g else None,
                 g or "not found (needed to simulate VHDL, not to index it)"))
    v = _dist("pywellen")
    rows.append(("traces: VCD, FST, GHW (pywellen)", v is not None,
                 f"pywellen {v}" if v else "pywellen is missing: pip install pywellen"))
    for sim, args in (("iverilog", ("-V",)), ("verilator", ("--version",))):
        got = _tool(sim, *args)
        rows.append((f"simulator {sim}", True if got else None, got or "not found"))
    from .report import find_browser
    w = _dist("weasyprint")
    b = find_browser()
    pdf = f"WeasyPrint {w}" if w else (f"headless browser {b}" if b else None)
    rows.append(("PDF reports", True if pdf else None,
                 pdf or "no WeasyPrint and no Chrome/Chromium: `report` writes HTML only "
                        "(pip install 'hdl-scope[pdf]')"))
    v = _dist("networkx")
    rows.append(("graph export (networkx)", True if v else None,
                 f"networkx {v}" if v else "not installed (pip install 'hdl-scope[graph]')"))
    for what, path in (("design index here", ".slang-scope/index.db"),
                       ("VHDL design index here", ".vhdl-scope/index.db"),
                       ("trace index here", ".wave-scope/trace.db")):
        hit = _nearest(path)
        rows.append((what, True if hit else None, hit or "none in this directory or above"))
    return rows


def doctor(argv: list[str]) -> int:
    from .color import BOLD, DIM, GREEN, RED, RESET, YELLOW, enabled
    rows = checks()
    color = enabled()
    width = max(len(w) for w, _, _ in rows)
    for what, ok, detail in rows:
        mark = {True: "ok", False: "MISSING", None: "-"}[ok]
        if color:
            c = {True: GREEN, False: RED + BOLD, None: DIM}[ok]
            mark = f"{c}{mark:<7}{RESET}"
            detail = detail if ok is not None else f"{YELLOW if 'VHDL' in what else DIM}" \
                                                   f"{detail}{RESET}"
        else:
            mark = f"{mark:<7}"
        print(f"{mark} {what:<{width}}  {detail}")
    return 1 if any(ok is False for _, ok, _ in rows) else 0


def skill_text() -> str:
    """The skill as the wheel ships it, or from the source tree (skills/hdl-scope)."""
    shipped = resources.files("hdl_scope").joinpath("skill", "SKILL.md")
    if shipped.is_file():
        return shipped.read_text("utf-8")
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "..", "skills", "hdl-scope", "SKILL.md"),
              encoding="utf-8") as f:
        return f.read()


def skill(argv: list[str]) -> int:
    if not argv:
        sys.stdout.write(skill_text())
        return 0
    if argv[0] in ("-h", "--help"):
        print(__doc__.split("\n\n", 1)[1].rstrip())
        return 0
    if argv[0] != "--install":
        print(f"hdl-scope skill: unknown argument {argv[0]} (skill [--install [DIR]])",
              file=sys.stderr)
        return 2
    base = argv[1] if len(argv) > 1 else os.path.join(os.path.expanduser("~"), ".claude",
                                                       "skills")
    out = os.path.join(base, "hdl-scope", "SKILL.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(skill_text())
    print(f"wrote {out}")
    return 0
