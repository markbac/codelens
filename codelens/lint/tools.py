"""Run ruff and pylint as separate processes with JSON output.

pylint is GPL-2 and is only ever run as ``python -m pylint``; CodeLens never imports it. Files are
passed in chunks so a large project stays under the Windows command-line limit.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from codelens.config import LinterConfig
from codelens.lint.needs import LintNeeds
from codelens.lint.rules import LintFinding

CHUNK = 150                                   # files per linter call
CODELENS_RUFF_RULES = "F,E9,B,S,D"
CODELENS_PYLINT_DISABLE = "C,R,I"             # errors and warnings only
# CodeLens's default ruff settings: PEP 257 docstrings, and asserts are not a security finding in tests
CODELENS_RUFF_CONFIG = (
    'lint.pydocstyle.convention = "pep257"',
    'lint.per-file-ignores = {"**/tests/**" = ["S101"], "**/test_*.py" = ["S101"], '
    '"**/*_test.py" = ["S101"], "**/conftest.py" = ["S101"]}',
)
_INSTALL = {"ruff": "pip install ruff", "pylint": "pip install codelens[python]"}

# Start the tool with the analysed folder kept off sys.path, so a `ruff` or `pylint` package in the
# project being analysed is never imported in its place. -E ignores PYTHON* variables (PYTHONPATH).
_BOOTSTRAP = ("import os, runpy, sys; cwd = os.getcwd(); "
              "sys.path[:] = [p for p in sys.path if p not in ('', '.', cwd)]; "
              "tool = sys.argv.pop(1); runpy.run_module(tool, run_name='__main__', alter_sys=True)")


@dataclass
class ToolRun:
    tool: str
    version: str | None
    findings: list[LintFinding] = field(default_factory=list)
    problem: str | None = None                # one line when the tool is missing or failed
    installed: bool = True


def not_installed(tool: str) -> str:
    return f"{tool} not installed: {_INSTALL[tool]}"


def tool_command(tool: str, *args: str) -> list[str]:
    """``python -m <tool> args`` without the working folder on sys.path."""
    return [sys.executable, "-E", "-X", "utf8", "-c", _BOOTSTRAP, tool, *args]


def available(tool: str) -> bool:
    """Whether ``python -m <tool>`` can run, found without importing the tool."""
    return importlib.util.find_spec(tool) is not None


def _has_section(path: Path, marker: str) -> bool:
    try:
        return path.is_file() and marker in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def project_config(tool: str, root: Path) -> Path | None:
    """The project's own config file for `tool` at `root`, if it has one."""
    root = Path(root)
    if tool == "ruff":
        for name in ("ruff.toml", ".ruff.toml"):
            if (root / name).is_file():
                return root / name
        return root / "pyproject.toml" if _has_section(root / "pyproject.toml", "[tool.ruff") else None
    for name in (".pylintrc", "pylintrc"):
        if (root / name).is_file():
            return root / name
    if _has_section(root / "setup.cfg", "[pylint"):
        return root / "setup.cfg"
    return root / "pyproject.toml" if _has_section(root / "pyproject.toml", "[tool.pylint") else None


def _uses_codelens_rules(tool: str, root: Path, cfg: LinterConfig) -> bool:
    if cfg.rules == "codelens":
        return True
    return cfg.rules == "auto" and project_config(tool, root) is None


def _run(cmd: list[str], root: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)


def _version(tool: str, root: Path) -> str | None:
    try:
        out = _run(tool_command(tool, "--version"), root).stdout
    except OSError:
        return None
    first = out.strip().splitlines()[0] if out.strip() else ""
    return first.split()[-1] if first.lower().startswith(tool) else (first or None)


def _arg(file: Path, root: Path) -> str:
    try:
        return os.path.relpath(file, root)
    except ValueError:                        # another drive on Windows
        return str(file)


def _failure(tool: str, proc: subprocess.CompletedProcess, why: str) -> str:
    tail = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()][-3:]
    detail = " | ".join(tail)[:300]
    return f"{tool} failed ({why}, exit {proc.returncode})" + (f": {detail}" if detail else "")


def _chunks(files: list[Path]):
    for i in range(0, len(files), CHUNK):
        yield files[i:i + CHUNK]


def _ruff_findings(data: list) -> list[LintFinding]:
    if not isinstance(data, list):
        raise TypeError("ruff output is not a list")
    out = []
    for d in data:
        code = d.get("code") or "E999"         # newer ruff reports syntax errors with no code
        name = d.get("name") or (d.get("url") or "").rstrip("/").rsplit("/", 1)[-1] or code
        row = (d.get("location") or {}).get("row") or 1
        out.append(LintFinding("ruff", code, name, d.get("message", ""), Path(d["filename"]).resolve(),
                               int(row), ""))
    return out


def _pylint_findings(data: dict) -> list[LintFinding]:
    out = []
    for d in data.get("messages", []):
        file = d.get("absolutePath") or d.get("path")
        if not file:
            continue
        out.append(LintFinding("pylint", d.get("messageId", ""), d.get("symbol", ""), d.get("message", ""),
                               Path(file).resolve(), max(int(d.get("line") or 1), 1), d.get("type", "")))
    return out


def _run_tool(tool: str, files: list[Path], root: Path, base_cmd: list[str], parse) -> ToolRun:
    if not files:
        return ToolRun(tool, None)
    if not available(tool):
        return ToolRun(tool, None, problem=not_installed(tool), installed=False)
    run = ToolRun(tool, _version(tool, root))
    for chunk in _chunks(files):
        try:
            proc = _run(base_cmd + [_arg(f, root) for f in chunk], root)
        except OSError as e:
            return ToolRun(tool, run.version, problem=f"{tool} failed: {e}")
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            why = "no output" if not proc.stdout.strip() else "unreadable output"
            return ToolRun(tool, run.version, problem=_failure(tool, proc, why))
        try:
            run.findings.extend(parse(data))
        except (KeyError, TypeError, AttributeError, ValueError):
            return ToolRun(tool, run.version, problem=_failure(tool, proc, "unexpected output"))
    return run


def _convention(name: str) -> str:
    return f'lint.pydocstyle.convention = "{name}"'


def run_ruff(files: list[Path], root: Path, cfg: LinterConfig, needs: LintNeeds | None = None) -> ToolRun:
    cmd = tool_command("ruff", "check", "--output-format", "json", "--no-fix", "--no-cache",
                       "--exit-zero", "--force-exclude")
    convention = needs.convention if needs else None
    if _uses_codelens_rules("ruff", root, cfg):
        cmd += ["--isolated", "--select", CODELENS_RUFF_RULES]
        for setting in CODELENS_RUFF_CONFIG:
            if convention and setting.startswith("lint.pydocstyle.convention"):
                setting = _convention(convention)
            cmd += ["--config", setting]
        if needs and needs.line_length:
            cmd += ["--config", f"line-length = {needs.line_length}"]
    elif convention:
        cmd += ["--config", _convention(convention)]
    if needs and needs.ruff:
        # on the command line, so the standard's codes win over the project's ignore list
        cmd += ["--extend-select", ",".join(needs.ruff)]
    return _run_tool("ruff", list(files), Path(root), cmd, _ruff_findings)


def run_pylint(files: list[Path], root: Path, cfg: LinterConfig, needs: LintNeeds | None = None) -> ToolRun:
    cmd = tool_command("pylint", "--output-format=json2", f"--jobs={cfg.jobs}", "--exit-zero")
    # after any --disable, so the standard's ids win over the project's or CodeLens's disable list
    enable = [f"--enable={','.join(needs.pylint)}"] if needs and needs.pylint else []
    if not _uses_codelens_rules("pylint", root, cfg):
        return _run_tool("pylint", list(files), Path(root), cmd + enable, _pylint_findings)
    with tempfile.TemporaryDirectory(prefix="codelens-pylint-") as tmp:
        rcfile = Path(tmp) / "pylintrc"
        rcfile.write_text("[MAIN]\n", encoding="utf-8")     # so no project config is read
        cmd += [f"--rcfile={rcfile}", f"--disable={CODELENS_PYLINT_DISABLE}", *enable]
        if needs and needs.line_length:
            cmd.append(f"--max-line-length={needs.line_length}")
        return _run_tool("pylint", list(files), Path(root), cmd, _pylint_findings)
