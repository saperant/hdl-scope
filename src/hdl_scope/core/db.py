"""The index file, for either language: where it is, opening it, and whether it is fresh.

The tables are each language's (hdl_scope.sv.db, hdl_scope.vhdl.db); what differs between
the two here is named by a `Kind`.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import sqlite3
from dataclasses import dataclass


class IndexError_(Exception):
    """A problem with the index that the user can act on."""


@dataclass(frozen=True)
class Kind:
    """One language's index, and the words its messages use."""

    tool: str            # the command: slang-scope
    lang: str            # its package: hdl_scope.sv
    default_db: str      # .slang-scope/index.db
    env: str             # the variable that names the index: SLANG_SCOPE_DB
    schema_version: str  # meta's schema value; an index with another is rebuilt
    build_hint: str      # how to build one, as a message says it: `slang-scope build ...`
    frontend: str        # what elaborates the design: slang
    frontend_meta: str   # the meta key of its version: pyslang
    frontend_label: str  # how the status line names that version: pyslang
    unit: str            # what a design is made of: module
    a_unit: str          # the same with its article: a module
    black_box: str       # an instance of nothing the build has: unknown module
    a_black_box: str     # the same with its article: an unknown module
    missing_unit: str    # an instance of nothing the build has, said of {name}
    param: str           # a value an instantiation sets: parameter
    scope_sep: str       # between a package and its member: ::
    has_ifdef: bool      # the language has `ifdef regions
    nocase: bool         # names compare without case
    checks: tuple[str, ...]  # what `check` looks for (core.checks.CATEGORIES)


def create(path: str, schema: str) -> sqlite3.Connection:
    """A new index beside `path` (path.tmp), with the tables of `schema`."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;")
    con.executescript(schema)
    return con


def finish(con: sqlite3.Connection, path: str, indexes: str) -> None:
    """Add the SQL indexes and put the finished index in place of any old one."""
    con.executescript(indexes)
    con.execute("ANALYZE")
    con.commit()
    con.close()
    os.replace(path + ".tmp", path)


def find_db(kind: Kind, path: str | None) -> str:
    """Locate the index: explicit path, the kind's variable, or search upwards from cwd."""
    if path:
        return path
    env = os.environ.get(kind.env)
    if env:
        return env
    d = os.getcwd()
    while True:
        cand = os.path.join(d, kind.default_db)
        if os.path.exists(cand):
            return cand
        parent = os.path.dirname(d)
        if parent == d:
            return kind.default_db
        d = parent


def open_ro(kind: Kind, path: str | None) -> sqlite3.Connection:
    path = find_db(kind, path)
    if not os.path.exists(path):
        raise IndexError_(f"no index at {path}: run {kind.build_hint} first")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    ver = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
    if ver is None or ver[0] != kind.schema_version:
        raise IndexError_(f"index {path} was built by another version: rebuild it")
    return con


def file_hash(path: str) -> str | None:
    """SHA-1 of a file's contents, None when it cannot be read."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()
    except OSError:
        return None


def file_row(path: str) -> tuple[float | None, int | None, str | None]:
    """(mtime, size, hash) of a source file as a build records it; Nones if it is none."""
    try:
        st = os.stat(path)
    except OSError:
        return None, None, None
    return st.st_mtime, st.st_size, file_hash(path)


def command_files(args: list[str], options: tuple[str, ...]) -> list[list]:
    """[path, mtime, size, hash] of the command files that `options` (-f ...) name in a
    build's arguments: when one of them changes, the list of sources may have, so the index
    is stale."""
    out = []
    for n, a in enumerate(args[:-1]):
        if a in options:
            path = os.path.abspath(args[n + 1])
            out.append([path, *file_row(path)])
    return out


def stale_files(con: sqlite3.Connection, limit: int = 3) -> list[str]:
    """Source files and command files whose contents changed (or that vanished) after the
    build. A file whose time changed but whose size and hash did not is not stale."""
    out = []
    rows = [tuple(r) for r in con.execute("SELECT path, mtime, size, hash FROM file")]
    extra = con.execute("SELECT value FROM meta WHERE key='inputs'").fetchone()
    if extra and extra[0]:
        rows += [(tuple(r) + (None,))[:4] for r in json.loads(extra[0])]
    for path, mtime, size, digest in rows:
        if mtime is None:
            continue  # not a file at build time either (a buffer the frontend made)
        try:
            st = os.stat(path)
        except OSError:
            out.append(path)
        else:
            if st.st_size != size or (st.st_mtime != mtime
                                      and (digest is None or file_hash(path) != digest)):
                out.append(path)
        if len(out) >= limit:
            break
    return out


def build_meta(kind: Kind, path: str) -> tuple[list[str], str, dict[str, str]]:
    """(arguments, working directory, all of meta) an index was built with. Works on an
    index of any schema version: rebuilding is how one gets a current one."""
    if not os.path.exists(path):
        raise IndexError_(f"no index at {path}: run {kind.build_hint} first")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        meta = dict(con.execute("SELECT key, value FROM meta"))
    except sqlite3.Error as ex:
        raise IndexError_(f"{path} is not a {kind.tool} index: {ex}") from ex
    finally:
        con.close()
    if not meta.get("args") or not meta.get("cwd"):
        raise IndexError_(f"index {path} does not record how it was built: run "
                          f"{kind.build_hint}")
    return shlex.split(meta["args"]), meta["cwd"], meta


def is_stale(kind: Kind, path: str) -> bool:
    """Whether an index is older than its sources, or was written by another version."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        ver = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        return ver is None or ver[0] != kind.schema_version or bool(stale_files(con, 1))
    except sqlite3.Error:
        return True
    finally:
        con.close()


def is_stale_version(kind: Kind, path: str) -> bool:
    """Whether an index was written by another schema version (or is no index)."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            ver = con.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return True
    return ver is None or ver[0] != kind.schema_version
