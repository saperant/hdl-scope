"""Read side of the index: the shared one (hdl_scope.core.index) for this language's index."""

from __future__ import annotations

from ..core.index import (  # noqa: F401
    SELECT,
    Inst,
    Node,
    QueryError,
    Sym,
    like,
    make_node,
    overlaps,
)
from ..core.index import Index as _Index
from . import db


class Index(_Index):
    kind = db.KIND
