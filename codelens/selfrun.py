"""The command line that runs this CodeLens in a subprocess.

Used where CodeLens analyses another revision in a temporary checkout (`architecture diff`,
`pr-check`). The working folder (the analysed source, which may hold its own ``codelens``
package) is replaced on the import path by the folder this CodeLens was imported from, and ``-E``
ignores ``PYTHONPATH``, so the subprocess runs this version whether it is installed or run from a
checkout. Not ``-I``: that also drops the user site-packages, where CodeLens's own dependencies
may be installed.
"""

import sys
from pathlib import Path

_BOOTSTRAP = "import runpy, sys; sys.path[0] = sys.argv.pop(1); runpy.run_module('codelens', run_name='__main__', alter_sys=True)"


def codelens_command(*args: str) -> list[str]:
    """``python -m codelens *args`` for this CodeLens, safe to run with the analysed tree as cwd."""
    package_root = str(Path(__file__).resolve().parent.parent)
    return [sys.executable, "-E", "-c", _BOOTSTRAP, package_root, *args]
