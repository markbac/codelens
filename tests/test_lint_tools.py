"""Running ruff and pylint as subprocesses (#139 PR 2)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from codelens.config import LinterConfig
from codelens.lint import tools
from codelens.lint.tools import available, project_config, run_pylint, run_ruff

FIXTURE = Path(__file__).parent / "fixtures" / "python_lint"
FILES = sorted(p.resolve() for p in FIXTURE.rglob("*.py"))
BAD = (FIXTURE / "pkg" / "bad.py").resolve()

needs_pylint = pytest.mark.skipif(not available("pylint") and not os.environ.get("CODELENS_REQUIRE_LIBCLANG"),
                                  reason="pylint not installed (pip install codelens[python])")


def codes(run, file=None):
    return {f.code for f in run.findings if file is None or f.file == file}


def copy_bad(tmp_path, pyproject=None):
    (tmp_path / "pkg").mkdir()
    shutil.copy(BAD, tmp_path / "pkg" / "bad.py")
    if pyproject:
        (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return [(tmp_path / "pkg" / "bad.py").resolve()]


def test_ruff_default_rules_on_fixture():
    run = run_ruff(FILES, FIXTURE, LinterConfig())
    assert run.problem is None and run.version
    assert {"F401", "F841", "B006", "S307", "D103"} <= codes(run, BAD)
    assert "E501" not in codes(run)
    f401 = next(f for f in run.findings if f.code == "F401" and f.file == BAD)
    assert (f401.tool, f401.line, f401.name) == ("ruff", 2, "unused-import")


def test_ruff_project_config_is_used(tmp_path):
    files = copy_bad(tmp_path, '[tool.ruff]\nline-length = 20\n[tool.ruff.lint]\nselect = ["E501"]\n')
    assert project_config("ruff", tmp_path) == tmp_path / "pyproject.toml"
    assert codes(run_ruff(files, tmp_path, LinterConfig())) == {"E501"}


def test_ruff_codelens_mode_ignores_project_config(tmp_path):
    files = copy_bad(tmp_path, '[tool.ruff]\nline-length = 20\n[tool.ruff.lint]\nselect = ["E501"]\n')
    found = codes(run_ruff(files, tmp_path, LinterConfig(rules="codelens")))
    assert "F401" in found and "E501" not in found


def test_ruff_project_exclude_is_honoured(tmp_path):
    files = copy_bad(tmp_path, '[tool.ruff]\nextend-exclude = ["pkg/bad.py"]\n')
    assert run_ruff(files, tmp_path, LinterConfig()).findings == []


def test_no_project_config(tmp_path):
    copy_bad(tmp_path)
    assert project_config("ruff", tmp_path) is None and project_config("pylint", tmp_path) is None
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    assert project_config("ruff", tmp_path) is None
    (tmp_path / ".pylintrc").write_text("[MAIN]\n", encoding="utf-8")
    assert project_config("pylint", tmp_path) == tmp_path / ".pylintrc"


@needs_pylint
def test_pylint_default_is_errors_and_warnings():
    run = run_pylint(FILES, FIXTURE, LinterConfig())
    assert run.problem is None and run.version
    assert {"W0611", "W0612", "W0102", "W0123"} <= codes(run, BAD)
    assert not any(c.startswith(("C", "R", "I")) for c in codes(run))
    w0612 = next(f for f in run.findings if f.code == "W0612")
    assert (w0612.kind, w0612.name, w0612.line) == ("warning", "unused-variable", 6)


@needs_pylint
def test_pylint_project_config_is_used(tmp_path):
    files = copy_bad(tmp_path, "[tool.pylint.'messages control']\ndisable = ['all']\nenable = ['W0612']\n")
    assert codes(run_pylint(files, tmp_path, LinterConfig())) == {"W0612"}


def test_paths_with_spaces_and_non_ascii():
    naive = (FIXTURE / "my dir" / "naïve.py").resolve()
    assert "F401" in codes(run_ruff(FILES, FIXTURE, LinterConfig()), naive)


@needs_pylint
def test_pylint_paths_with_spaces_and_non_ascii():
    naive = (FIXTURE / "my dir" / "naïve.py").resolve()
    assert "W0611" in codes(run_pylint(FILES, FIXTURE, LinterConfig()), naive)


def test_files_are_chunked(monkeypatch):
    whole = run_ruff(FILES, FIXTURE, LinterConfig())
    calls = []
    real = subprocess.run

    def counting(cmd, *a, **k):
        if "check" in cmd:
            calls.append(cmd)
        return real(cmd, *a, **k)

    monkeypatch.setattr(tools, "CHUNK", 2)
    monkeypatch.setattr(tools.subprocess, "run", counting)
    chunked = run_ruff(FILES, FIXTURE, LinterConfig())
    assert len(calls) == (len(FILES) + 1) // 2
    assert sorted(map(repr, chunked.findings)) == sorted(map(repr, whole.findings))


def test_missing_tool(monkeypatch):
    monkeypatch.setattr(tools, "available", lambda tool: False)
    run = run_pylint(FILES, FIXTURE, LinterConfig())
    assert run.problem == "pylint not installed: pip install codelens[python]" and run.findings == []
    assert run_ruff(FILES, FIXTURE, LinterConfig()).problem == "ruff not installed: pip install ruff"


def test_crashing_tool(monkeypatch):
    def crash(cmd, *a, **k):
        if "--version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "ruff 0.0.0\n", "")
        return subprocess.CompletedProcess(cmd, 2, "", "error: boom\n")

    monkeypatch.setattr(tools.subprocess, "run", crash)
    run = run_ruff(FILES, FIXTURE, LinterConfig())
    assert run.problem.startswith("ruff failed") and "boom" in run.problem and run.findings == []


def test_unreadable_output(monkeypatch):
    def garbage(cmd, *a, **k):
        return subprocess.CompletedProcess(cmd, 0, "ruff 0.0.0\n" if "--version" in cmd else "not json", "")

    monkeypatch.setattr(tools.subprocess, "run", garbage)
    assert run_ruff(FILES, FIXTURE, LinterConfig()).problem.startswith("ruff failed")


def test_clean_file_has_no_findings():
    clean = (FIXTURE / "pkg" / "clean.py").resolve()
    assert codes(run_ruff(FILES, FIXTURE, LinterConfig()), clean) == set()


def test_no_files_runs_nothing(monkeypatch):
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: pytest.fail("ran a linter"))
    assert run_ruff([], FIXTURE, LinterConfig()).findings == []
