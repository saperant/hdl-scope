"""`hdl-scope mcp`: one server for the design and its trace, in the language of the files."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

WAVE = Path(__file__).parent / "wave" / "fixtures"


def talk(messages: list[dict], cwd: Path, *args: str) -> dict:
    lines = "".join(json.dumps(m) + "\n" for m in messages)
    env = {k: v for k, v in os.environ.items() if not k.endswith("_SCOPE_DB")}
    done = subprocess.run([sys.executable, "-m", "hdl_scope.cli", "mcp", *args],
                          input=lines, capture_output=True, text=True, timeout=120, cwd=cwd,
                          env=env)
    assert done.returncode == 0, done.stderr
    return {d["id"]: d for d in map(json.loads, done.stdout.splitlines())}


def call(n: int, command: str) -> dict:
    return {"jsonrpc": "2.0", "id": n, "method": "tools/call",
            "params": {"name": "hdl_scope", "arguments": {"command": command}}}


def text(got: dict, n: int) -> str:
    return got[n]["result"]["content"][0]["text"]


def test_design_and_trace_in_one_session(tmp_path):
    shutil.copytree(WAVE / "rtl", tmp_path / "rtl")
    shutil.copy(WAVE / "verilator.fst", tmp_path)
    got = talk([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        call(3, "build rtl/top.sv rtl/acc.sv --top top"),
        call(4, "drivers top.u_acc.acc_q"),
        call(5, "build --trace verilator.fst --index .slang-scope/index.db"),
        call(6, "wave why u_acc.acc_q @12"),
        call(7, "when top.u_acc.state_q == 2 --first 1"),
        call(8, "sv mcp"),
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
         "params": {"name": "hdl_scope_batch",
                    "arguments": {"commands": ["status", "wave status"]}}},
    ], tmp_path)
    assert got[1]["result"]["serverInfo"]["name"] == "hdl-scope"
    assert "VHDL" in got[1]["result"]["instructions"]
    assert [t["name"] for t in got[2]["result"]["tools"]] == ["hdl_scope", "hdl_scope_batch"]
    assert "slang reported 0 errors" in text(got, 3)
    assert "acc.sv:" in text(got, 4) and not got[4]["result"]["isError"]
    assert "matched to the design" in text(got, 5) or "indexed" in text(got, 5)
    assert text(got, 6).splitlines()[0] == "top.u_acc.acc_q = 0x1a @12 (since @12; before 0x12)"
    assert text(got, 7).startswith("@")
    assert got[8]["result"]["isError"] and "not available" in text(got, 8)
    both = text(got, 9)
    assert "by slang-scope" in both and "## wave status" in both
