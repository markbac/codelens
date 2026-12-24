"""
Tests for release package verification and CLI entry points.
"""

import re
import subprocess
import sys
from pathlib import Path

from codelens.cli.commands import __version__


def test_version_string():
    assert __version__ == "0.32.0"


def test_install_instructions_use_the_repository_at_this_version():
    """CodeLens is not on PyPI, so a plain `pip install codelens` fails, or gets whoever takes the name."""
    root = Path(__file__).resolve().parent.parent
    files = [root / "README.md", *(root / "ci").rglob("*.yml"), *(root / "docs" / "guide").glob("*.md")]
    text = "\n".join(p.read_text(encoding="utf-8") for p in files)
    assert not re.findall(r"pip install codelens(?![\w-])", text)
    pins = re.findall(r"markbac/codelens@v([\d.]+\d)", text)
    assert pins and set(pins) == {__version__}


def test_cli_help_execution():
    res = subprocess.run([sys.executable, "main.py", "--help"], capture_output=True, text=True)
    assert res.returncode == 0
    assert "codelens -- Embedded C Architecture & Static Analysis Platform" in res.stdout
