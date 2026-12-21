"""Structural difference between two indexes: the shared one (hdl_scope.core.diff)."""

from ..core import diff as _diff
from ..core.diff import body_facts, diff  # noqa: F401


def base_index(ix_path: str, ref: str) -> str:
    """An index of the design at a git revision (see hdl_scope.core.diff.base_index)."""
    return _diff.base_index("hdl_scope.vhdl", ix_path, ref)
