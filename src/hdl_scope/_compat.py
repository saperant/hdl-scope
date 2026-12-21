"""The import names of the three tools that hdl-scope replaces.

`slang_scope`, `vhdl_scope` and `wave_scope` are `hdl_scope.sv`, `hdl_scope.vhdl` and
`hdl_scope.wave` under their old names: the same module objects, so that a class imported one
way is the class imported the other way (`slang_scope.trace.Edge is hdl_scope.sv.trace.Edge`).
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import sys

ALIASES = {"slang_scope": "hdl_scope.sv", "vhdl_scope": "hdl_scope.vhdl",
           "wave_scope": "hdl_scope.wave"}


class _Loader(importlib.abc.Loader):
    def __init__(self, target: str):
        self.target = target

    def create_module(self, spec):
        module = importlib.import_module(self.target)
        self._spec = module.__spec__
        return module

    def exec_module(self, module):
        # the module already ran; importing it under the old name set its __spec__ to the
        # alias's, so give it back its own
        module.__spec__ = self._spec


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        root, _, rest = name.partition(".")
        if root not in ALIASES or not rest:
            return None
        return importlib.machinery.ModuleSpec(name, _Loader(f"{ALIASES[root]}.{rest}"))


def alias(old: str) -> None:
    """Make `old` and its submodules the modules of ALIASES[old]."""
    if not any(isinstance(f, _Finder) for f in sys.meta_path):
        sys.meta_path.insert(0, _Finder())
    sys.modules[old] = importlib.import_module(ALIASES[old])
