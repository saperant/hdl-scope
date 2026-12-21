"""Generate the benchmark's cases: each bug of cases.py applied to its design, simulated until
the testbench fails, and indexed (the design, and the trace joined with it).

    python bench/make.py [OUT] [--only NAME...]      (default OUT: bench/out)

Needs Icarus Verilog (iverilog, vvp) for SystemVerilog and GHDL for VHDL, and hdl-scope with
GHDL's Python binding for the VHDL index. Each case ends up in OUT/NAME:

    rtl/            the design with the bug (no testbench)
    tb/             the testbench
    sim.vcd|ghw     the trace of the failing run
    case.json       the bug (file, line, kind) and the failure (signal, time, expected, got)
    .slang-scope/ or .vhdl-scope/, .wave-scope/   the indexes

and each design's run without a bug in OUT/golden-LANG-DESIGN, for a comparison.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from cases import CASES, Case  # noqa: E402

FAIL = re.compile(r"FAIL time=(\d+) signal=(\S+) expected=(\S+) got=(\S+)")


def hdl_scope(*args: str, cwd: Path) -> str:
    done = subprocess.run([sys.executable, "-m", "hdl_scope.cli", *args], cwd=cwd,
                          capture_output=True, text=True)
    if done.returncode not in (0, 3):
        raise RuntimeError(f"hdl-scope {' '.join(args)} in {cwd}: {done.stderr.strip()}")
    return done.stdout


def simulate(lang: str, where: Path) -> str:
    """Run the testbench in `where` (rtl/ and tb/ beside it); its output."""
    rtl = sorted(p.name for p in (where / "rtl").iterdir())
    if lang == "sv":
        srcs = [f"rtl/{n}" for n in rtl] + ["tb/tb.sv"]
        subprocess.run(["iverilog", "-g2012", "-o", "sim.vvp", *srcs], cwd=where, check=True,
                       capture_output=True, text=True)
        done = subprocess.run(["vvp", "-n", "sim.vvp"], cwd=where, capture_output=True,
                              text=True)
        (where / "sim.vvp").unlink()
        return done.stdout
    order = sorted(rtl, key=lambda n: n == "top.vhd")  # the top after what it instantiates
    srcs = [f"rtl/{n}" for n in order] + ["tb/tb.vhd"]
    work = where / "ghdl-work"
    work.mkdir(exist_ok=True)
    opts = ["--std=08", f"--workdir={work}"]
    subprocess.run(["ghdl", "-a", *opts, *srcs], cwd=where, check=True, capture_output=True,
                   text=True)
    done = subprocess.run(["ghdl", "--elab-run", *opts, "tb", "--wave=sim.ghw"], cwd=where,
                          capture_output=True, text=True)
    shutil.rmtree(work)
    return done.stdout + done.stderr


def index(lang: str, where: Path) -> None:
    rtl = sorted(f"rtl/{p.name}" for p in (where / "rtl").iterdir())
    if lang == "sv":
        hdl_scope("build", *rtl, "--top", "top", cwd=where)
        design, trace = ".slang-scope/index.db", "sim.vcd"
    else:
        rtl = sorted(rtl, key=lambda n: n.endswith("top.vhd"))
        hdl_scope("build", "--top", "top", "--std=08", *rtl, cwd=where)
        design, trace = ".vhdl-scope/index.db", "sim.ghw"
    hdl_scope("build", "--trace", trace, "--index", design, cwd=where)


def prepare(lang: str, design: str, where: Path) -> None:
    src = HERE / "designs" / lang / design
    if where.exists():
        shutil.rmtree(where)
    (where / "rtl").mkdir(parents=True)
    (where / "tb").mkdir()
    for p in src.iterdir():
        dest = where / ("tb" if p.stem == "tb" else "rtl") / p.name
        shutil.copy(p, dest)


def make_case(case: Case, out: Path) -> dict:
    where = out / case.name
    prepare(case.lang, case.design, where)
    path = where / "rtl" / case.file
    text = path.read_text()
    if text.count(case.old) != 1:
        raise RuntimeError(f"{case.name}: the old text occurs {text.count(case.old)} times")
    line = text[:text.index(case.old)].count("\n") + 1
    path.write_text(text.replace(case.old, case.new))
    output = simulate(case.lang, where)
    m = FAIL.search(output)
    info = {"name": case.name, "lang": case.lang, "design": case.design, "kind": case.kind,
            "about": case.about,
            "bug": {"file": f"rtl/{case.file}", "line": line},
            "failure": None}
    if m:
        info["failure"] = {"time_ps": int(m.group(1)), "signal": m.group(2),
                           "expected": m.group(3), "got": m.group(4)}
        index(case.lang, where)
    (where / "case.json").write_text(json.dumps(info, indent=2) + "\n")
    return info


def make_golden(lang: str, design: str, out: Path) -> None:
    where = out / f"golden-{lang}-{design}"
    prepare(lang, design, where)
    output = simulate(lang, where)
    if "PASS" not in output or FAIL.search(output):
        raise RuntimeError(f"the {lang} {design} design without a bug does not pass:\n{output}")
    index(lang, where)


def main(argv: list[str]) -> int:
    args = list(argv)
    only = None
    if "--only" in args:
        at = args.index("--only")
        only = set(args[at + 1:])
        args = args[:at]
    out = Path(args[0]) if args else HERE / "out"
    out.mkdir(parents=True, exist_ok=True)
    cases = [c for c in CASES if only is None or c.name in only]
    for lang, design in sorted({(c.lang, c.design) for c in cases}):
        make_golden(lang, design, out)
        print(f"golden-{lang}-{design}: passes")
    bad = 0
    for case in cases:
        info = make_case(case, out)
        f = info["failure"]
        if f is None:
            bad += 1
            print(f"{case.name}: the testbench did not fail (not a usable case)")
        else:
            print(f"{case.name}: fails at {f['time_ps'] // 1000} ns, {f['signal']} "
                  f"expected {f['expected']} got {f['got']}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
