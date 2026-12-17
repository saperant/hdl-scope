"""The index: one SQLite file per trace."""

from __future__ import annotations

import os
import sqlite3

DEFAULT_DB = os.path.join(".wave-scope", "trace.db")
SCHEMA_VERSION = "3"

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);

-- One row per name in the trace. Several names can share one signal (sid): a port and the
-- net it connects to, dumped once by the simulator. width is NULL for a real or a string.
-- kind: the dumper's variable type (wire, reg, logic, real, string, ...).
CREATE TABLE var(id INTEGER PRIMARY KEY, path TEXT UNIQUE, name TEXT, scope TEXT,
                 width INTEGER, kind TEXT, direction TEXT, sid INTEGER);

-- The value of a signal from time t (in the trace's ticks) on. Only real changes are
-- stored: of several changes at one time the last, and a change to the same value never.
-- v: a known value as lower-case hex digits; with x or z bits 'u' and the bits, most
-- significant first; a real 'r' and its repr; a string 's' and the text.
CREATE TABLE chg(sid INTEGER, t INTEGER, v TEXT, PRIMARY KEY(sid, t)) WITHOUT ROWID;

-- Enum labels of a variable, from the trace (FST carries enum tables; VCD does not).
CREATE TABLE enum(sid INTEGER, value INTEGER, label TEXT, PRIMARY KEY(sid, value));

-- Every clock found, on each edge. Clock 0 defines cycles (by default its rising edge).
CREATE TABLE clock(id INTEGER PRIMARY KEY, path TEXT, edge TEXT);

-- Edges of each clock: edge n starts that clock's cycle n.
CREATE TABLE edge(clk INTEGER, n INTEGER, t INTEGER, PRIMARY KEY(clk, n)) WITHOUT ROWID;
"""

INDEXES = """
CREATE INDEX var_name ON var(name);
CREATE INDEX var_sid ON var(sid);
"""


class IndexError_(Exception):
    """No index, or one this version cannot read."""


def find_db(path: str | None) -> str:
    """The index to use: the one given, or the nearest .wave-scope/trace.db upwards."""
    if path:
        if not os.path.exists(path):
            raise IndexError_(f"no index at {path}")
        return path
    d = os.getcwd()
    while True:
        cand = os.path.join(d, DEFAULT_DB)
        if os.path.exists(cand):
            return cand
        parent = os.path.dirname(d)
        if parent == d:
            raise IndexError_("no .wave-scope/trace.db here or above; run "
                              "`wave-scope build --trace FILE` first")
        d = parent


def read_meta(path: str | None) -> tuple[str, dict[str, str]]:
    """(the index's path, its meta table), from an index of any version: what rebuild needs."""
    p = find_db(path)
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    try:
        return p, dict(con.execute("SELECT key, value FROM meta"))
    except sqlite3.Error as e:
        raise IndexError_(f"{p} is not a wave-scope index ({e})") from e
    finally:
        con.close()


def open_ro(path: str | None) -> sqlite3.Connection:
    p = find_db(path)
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    ver = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
    if not ver or ver[0] != SCHEMA_VERSION:
        raise IndexError_(f"{p} was written by another version of wave-scope; "
                          "run `wave-scope rebuild`")
    return con


def create(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.executescript(SCHEMA)
    return con


def finish(con: sqlite3.Connection, path: str) -> None:
    con.executescript(INDEXES)
    con.commit()
    con.close()
    os.replace(path + ".tmp", path)
