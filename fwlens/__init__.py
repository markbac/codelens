"""FWLens is now CodeLens: ``import fwlens`` and ``fwlens.<module>`` load the ``codelens`` modules.

Kept so code and scripts written for FWLens keep working. It will be removed in a later
release: import ``codelens`` instead.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import sys
import warnings

warnings.warn("the 'fwlens' package is now 'codelens'; import codelens instead",
              DeprecationWarning, stacklevel=2)


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Serve ``fwlens.x.y`` as the already-imported module ``codelens.x.y``."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith("fwlens.") and fullname != "fwlens.__main__":
            return importlib.util.spec_from_loader(fullname, self)
        return None

    def create_module(self, spec):
        return importlib.import_module("codelens" + spec.name[len("fwlens"):])

    def exec_module(self, module):
        pass


if not any(isinstance(f, _Alias) for f in sys.meta_path):
    sys.meta_path.insert(0, _Alias())

from codelens import *  # noqa: E402,F401,F403
from codelens import __version__  # noqa: E402,F401


def main() -> None:
    """The old ``fwlens`` command: runs ``codelens``."""
    print("fwlens is now codelens; the fwlens command will be removed in a later release.", file=sys.stderr)
    from codelens.cli.commands import main as codelens_main
    codelens_main()
