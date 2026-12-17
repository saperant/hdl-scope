"""The index: one SQLite file per trace."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile

DEFAULT_DB = os.path.join(".wave-scope", "trace.db")
SCHEMA_VERSION = "5"

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);

-- One row per name in the trace. Several names can share one signal (sid): a port and the
-- net it connects to, dumped once by the simulator. width is NULL for a real or a string.
-- kind: the dumper's variable type (wire, reg, logic, real, string, ...).
-- net: one id for names that are one net though dumped under several ids (a port and the
-- net it connects to, in Icarus): the same leaf name and width, and the same changes.
CREATE TABLE var(id INTEGER PRIMARY KEY, path TEXT UNIQUE, name TEXT, scope TEXT,
                 width INTEGER, kind TEXT, direction TEXT, sid INTEGER, net INTEGER,
                 signed INTEGER DEFAULT 0);
-- signed, a direction a VCD lacks, and enum labels a VCD lacks come from the design index
-- when the build is given one (build --index).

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


class Error(Exception):
    """Every error wave-scope reports: a bad question, a trace it cannot read, no index."""


class IndexError_(Error):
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
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    except sqlite3.Error as e:
        raise IndexError_(f"cannot open {p}: {e}") from e
    try:
        return p, dict(con.execute("SELECT key, value FROM meta"))
    except sqlite3.Error as e:
        raise IndexError_(f"{p} is not a wave-scope index ({e})") from e
    finally:
        con.close()


def index_for(trace: str, base: str | None = None) -> str:
    """Where an index of a trace goes when nobody names one: under base (default: a
    .wave-scope folder beside the trace, or $WAVE_SCOPE_CACHE), named after the trace and a
    hash of its full path, so traces of one name in several run folders do not collide."""
    full = os.path.abspath(trace)
    base = base or os.environ.get("WAVE_SCOPE_CACHE") or \
        os.path.join(os.path.dirname(full), ".wave-scope")
    if not os.access(os.path.dirname(base) or ".", os.W_OK) and not os.path.isdir(base):
        base = os.path.join(os.getcwd(), ".wave-scope")
    key = hashlib.sha1(full.encode()).hexdigest()[:10]
    return os.path.join(base, f"{os.path.basename(trace).replace('.', '_')}-{key}.db")


def is_fresh(index: str, trace: str) -> bool:
    """Whether an index exists, is of this version and was built from the trace as it is."""
    try:
        _, meta = read_meta(index)
        st = os.stat(trace)
    except (IndexError_, OSError):
        return False
    return (meta.get("schema") == SCHEMA_VERSION and meta.get("trace") == os.path.abspath(trace)
            and meta.get("trace_mtime") == repr(st.st_mtime)
            and meta.get("trace_size") == str(st.st_size))


def open_ro(path: str | None) -> sqlite3.Connection:
    p = find_db(path)
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        ver = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
    except sqlite3.Error as e:
        raise IndexError_(f"{p} is not a wave-scope index ({e})") from e
    if not ver or ver[0] != SCHEMA_VERSION:
        raise IndexError_(f"{p} was written by another version of wave-scope; "
                          "run `wave-scope rebuild`")
    return con


def create(path: str) -> tuple[sqlite3.Connection, str]:
    """A new index, written to a temporary file of its own beside path (so builds running
    at once do not meet), and that file's name for finish or abandon."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=os.path.basename(path) + ".", suffix=".tmp")
    os.close(fd)
    con = sqlite3.connect(tmp)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.executescript(SCHEMA)
    return con, tmp


def finish(con: sqlite3.Connection, tmp: str, path: str) -> None:
    con.executescript(INDEXES)
    con.commit()
    con.close()
    os.replace(tmp, path)  # atomic: a reader sees the old index or the new one


def abandon(con: sqlite3.Connection, tmp: str) -> None:
    try:
        con.close()
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
