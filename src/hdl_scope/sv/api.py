"""Python interface to a SystemVerilog index: the shared one (hdl_scope.core.api), whose
docstring shows its use."""

from __future__ import annotations

from ..core.api import (  # noqa: F401
    ROLE_NAMES,
    Assertion,
    ConeItem,
    Crossing,
    Finding,
    Instance,
    Module,
    QueryError,
    Register,
    SearchLimit,
    Signal,
    StateMachine,
    Step,
    __all__,
)
from ..core.api import Design as _Design
from .core import Index


class Design(_Design):
    __doc__ = _Design.__doc__
    _index = Index
    _lang = "hdl_scope.sv"
