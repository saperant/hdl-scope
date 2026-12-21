"""Color for people at a terminal: the assignments taken, the conditions true or false, and
file:line references stand out in `why` and the other trace answers.

On when stdout is a terminal, unless NO_COLOR is set (https://no-color.org);
HDL_SCOPE_COLOR=always or never overrides both. Never in --json or --envelope output, and
never for an agent reading a pipe.
"""

from __future__ import annotations

import os
import re
import sys

RESET = "\033[0m"
BOLD, DIM = "\033[1m", "\033[2m"
RED, GREEN, YELLOW, CYAN = "\033[31m", "\033[32m", "\033[33m", "\033[36m"

_WHERE = re.compile(r"(?<![\w/.])((?:[\w./-]+/)?[\w.-]+\.(?:sv|svh|v|vh|vhd|vhdl):\d+)")
_STATE = re.compile(r"\[(taken[^\]]*|not taken|open[^\]]*|overridden[^\]]*)\]")
_HOLDS = re.compile(r": (true|false|unknown)(?=  \(|$)")


def enabled(stream=None) -> bool:
    force = os.environ.get("HDL_SCOPE_COLOR", "").lower()
    if force in ("always", "1", "yes"):
        return True
    if force in ("never", "0", "no") or "NO_COLOR" in os.environ:
        return False
    stream = stream or sys.stdout
    return bool(getattr(stream, "isatty", lambda: False)())


def paint(line: str) -> str:
    """One line of an answer, colored."""
    body = line.lstrip(" ")
    pad = line[:len(line) - len(body)]
    if body.startswith("-- "):
        return f"{pad}{DIM}{body}{RESET}"
    if body.startswith("every input is the same"):
        return f"{pad}{BOLD}{RED}{body}{RESET}"
    if " first differs @" in body:
        sig, _, rest = body.partition(" first differs ")
        return f"{pad}{BOLD}{sig}{RESET} first differs {rest}"
    if body.startswith("<- "):
        body = f"{GREEN}<-{RESET} " + body[3:]
    elif body.startswith("<? "):
        body = f"{YELLOW}<?{RESET} " + body[3:]
    body = _WHERE.sub(lambda m: f"{CYAN}{m[1]}{RESET}", body)
    body = _STATE.sub(lambda m: "[" + _state_color(m[1]) + m[1] + RESET + "]", body)
    body = _HOLDS.sub(lambda m: ": " + {"true": GREEN, "false": RED, "unknown": YELLOW}[m[1]]
                      + m[1] + RESET, body)
    return pad + body


def _state_color(state: str) -> str:
    if state.startswith("taken"):
        return GREEN
    return YELLOW if state.startswith("open") else DIM


def lines(out: list[str], stream=None) -> list[str]:
    return [paint(ln) for ln in out] if enabled(stream) else out
