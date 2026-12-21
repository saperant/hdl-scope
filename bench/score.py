"""Score the tools on the benchmark: starting from the testbench's failure, follow `why`
back through the design and the trace, and see whether, and how soon, it reaches the bug.

    python bench/score.py [OUT] [--depth N] [--json]      (default OUT: bench/out)

This stands in for an agent that does nothing but follow `why` mechanically. Two walks:

- blind: from the failing signal, every signal the active assignment read, breadth first;
- guided: only the signals whose value differs from the run without the bug at that cycle
  (what `wave diff` against a passing run tells an agent);
- vs: one `why --vs` call against the run without the bug, which follows the inputs that
  differ back to where the two runs first part; found when it ends at the bug's line.

A case is found when the walk visits the bug's line as the active assignment ("exact"),
or an assignment just below it, under the condition the bug changed ("near"). The steps are
the `why` calls until then: about the number of questions an agent asks.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent


def ask(where: Path, *args: str):
    done = subprocess.run([sys.executable, "-m", "hdl_scope.cli", *args, "--json"], cwd=where,
                          capture_output=True, text=True)
    if done.returncode not in (0, 3):
        return None, done.stderr.strip()
    return json.loads(done.stdout), None


def trace_name(signal: str) -> str:
    """The testbench instantiates the design's top as tb.dut."""
    return "tb.dut." + signal.split(".", 1)[1] if signal.startswith("top.") else signal


class Golden:
    """Values of the run without the bug, by (signal, cycle)."""

    def __init__(self, where: Path):
        self.where, self.memo = where, {}

    def value(self, signal: str, cycle: int):
        key = (signal, cycle)
        if key not in self.memo:
            got, _ = ask(self.where, "value", trace_name(signal), f"@{cycle}")
            self.memo[key] = got[0].get("value") if got else None
        return self.memo[key]


def walk(where: Path, failure: dict, bug: dict, depth: int, golden: Golden | None) -> dict:
    start = (failure["signal"], f"@{failure['time_ps'] - 1}ps")
    queue = deque([(start, 0)])
    seen = {start}
    steps, problems = 0, []
    visited_lines: list[tuple[str, int]] = []
    result = {"found": None, "steps": None, "depth": None}
    while queue:
        (signal, at), level = queue.popleft()
        got, err = ask(where, "why", signal, at)
        steps += 1
        if got is None:
            problems.append(f"why {signal} {at}: {err}")
            continue
        for rec in got:
            drivers = rec.get("drivers", [])
            # an agent follows the assignment taken; with none taken, the open ones
            sure = any(d.get("taken") for d in drivers)
            for d in drivers:
                taken = d.get("taken", True if d.get("kind") == "port" else False)
                if not (taken or (taken is None and not sure)):
                    continue
                loc = (d.get("file"), d.get("line"))
                visited_lines.append(loc)
                if loc == (bug["file"], bug["line"]):
                    result.update(found="exact", steps=steps, depth=level)
                elif (result["found"] is None and loc[0] == bug["file"] and loc[1] is not None
                      and 0 < loc[1] - bug["line"] <= 3):
                    result.update(found="near", steps=steps, depth=level)
                if result["found"] == "exact":
                    break
                if level >= depth:
                    continue
                cycle = d.get("cycle", rec.get("cycle"))
                nxt = []
                if d.get("kind") == "port" and d.get("signal"):
                    nxt.append(d["signal"])
                reads = dict(d.get("reads") or {})
                for c in d.get("conditions") or []:
                    reads.update(c.get("reads") or {})
                for sig, val in reads.items():
                    if val is None:
                        problems.append(f"{sig} @{cycle}: not in the trace")
                        continue
                    if golden is not None and golden.value(sig, cycle) == val:
                        continue  # as in the passing run: not where it went wrong
                    nxt.append(sig)
                for sig in nxt:
                    key = (sig, f"@{cycle}")
                    if key not in seen:
                        seen.add(key)
                        queue.append((key, level + 1))
            if result["found"] == "exact":
                break
        if result["found"] == "exact":
            break
    result["calls"] = steps
    result["problems"] = sorted(set(problems))[:8]
    return result


def walk_vs(where: Path, failure: dict, bug: dict, golden: Path) -> dict:
    at = f"@{failure['time_ps'] - 1}ps"
    got, err = ask(where, "why", failure["signal"], at, "--vs",
                   str(golden / ".wave-scope" / "trace.db"))
    result = {"found": None, "steps": None, "calls": 1, "problems": [err] if err else []}
    if got is None:
        return result
    rec = got[0]
    root = rec.get("root") or {}
    lines = [(d["file"], d["line"]) for d in root.get("parted", [])]
    if (bug["file"], bug["line"]) in lines:
        result.update(found="exact", steps=1)
    elif any(f == bug["file"] and 0 < ln - bug["line"] <= 3 for f, ln in lines):
        result.update(found="near", steps=1)
    result["hops"] = len(rec.get("chain", []))
    return result


def main(argv: list[str]) -> int:
    args = list(argv)
    depth, as_json = 8, "--json" in args
    if "--depth" in args:
        depth = int(args[args.index("--depth") + 1])
    rest = [a for i, a in enumerate(args) if not a.startswith("--")
            and (i == 0 or args[i - 1] != "--depth")]
    out = Path(rest[0]) if rest else HERE / "out"
    rows = []
    for case_file in sorted(out.glob("*/case.json")):
        case = json.loads(case_file.read_text())
        if case["failure"] is None:
            continue
        where = case_file.parent
        golden = Golden(out / f"golden-{case['lang']}-{case['design']}")
        blind = walk(where, case["failure"], case["bug"], depth, None)
        guided = walk(where, case["failure"], case["bug"], depth, golden)
        vs = walk_vs(where, case["failure"], case["bug"],
                     out / f"golden-{case['lang']}-{case['design']}")
        rows.append({"name": case["name"], "kind": case["kind"], "blind": blind,
                     "guided": guided, "vs": vs})
    if as_json:
        print(json.dumps(rows, indent=1))
        return 0

    def cell(r: dict) -> str:
        if not r["found"]:
            return f"no ({r['calls']} calls)"
        return f"{r['found']} in {r['steps']}"

    print(f"{'case':32} {'kind':10} {'blind':16} {'guided':16} {'vs':16}")
    for r in rows:
        print(f"{r['name']:32} {r['kind']:10} {cell(r['blind']):16} {cell(r['guided']):16} "
              f"{cell(r['vs']):16}")
    for walk_name in ("blind", "guided", "vs"):
        found = [r for r in rows if r[walk_name]["found"]]
        print(f"{walk_name}: {len(found)} of {len(rows)} found"
              + (f", {sum(r[walk_name]['steps'] for r in found) / len(found):.1f} why calls "
                 "on average" if found else ""))
    problems = sorted({p for r in rows for p in r["blind"]["problems"]})
    if problems:
        print("\nwhere the walk got stuck:")
        for p in problems[:30]:
            print("  " + p)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
