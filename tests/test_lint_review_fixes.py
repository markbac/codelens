"""Fixes from the whole-branch review of the ruff/pylint support (#139 PR 2)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from codelens.baseline import compute_breaches
from codelens.config import LinterConfig, StandardsConfig, load_config
from codelens.lint import tools
from codelens.lint.rules import LintFinding, severity_of
from codelens.parser.pipeline import run_pipeline

FIXTURES = Path(__file__).parent / "fixtures"


def make_config(root: Path, out: Path, extra: str = "", source: str = "."):
    cfg = root / "config.yaml"
    cfg.write_text(f"project:\n  source_dir: {source}\n{extra}output:\n  reports_dir: {out.as_posix()}/reports\n"
                   f"  exports_dir: {out.as_posix()}/exports\n  cache_dir: {out.as_posix()}/cache\n",
                   encoding="utf-8")
    return load_config(cfg)


def setup(tmp_path, extra=""):
    shutil.copytree(FIXTURES / "python_lint", tmp_path / "src")
    config = make_config(tmp_path / "src", tmp_path / "out", extra)
    return run_pipeline(config), config


def lint_only(breaches):
    return [b for b in breaches if b.metric.startswith(("ruff:", "pylint:"))]


def refuse_linters(monkeypatch):
    real = subprocess.run

    def guard(cmd, *a, **k):
        if any(part in ("ruff", "pylint") for part in cmd):
            raise AssertionError(f"a linter ran: {cmd}")
        return real(cmd, *a, **k)

    monkeypatch.setattr(tools.subprocess, "run", guard)


# Critical 1: a deviation for a code with no finding this run must not crash the analysis
def test_deviation_for_an_absent_code_does_not_crash(tmp_path):
    model, config = setup(tmp_path)
    dev = tmp_path / "dev.yaml"
    dev.write_text(yaml.safe_dump({"deviations": [
        {"id": "DEV-1", "standard": "ruff", "rule": "B904", "type": "project", "justification": "none yet"},
        {"id": "DEV-2", "standard": "pylint", "rule": "W0703", "type": "project", "justification": "none yet"},
    ]}), encoding="utf-8")
    config.standards = StandardsConfig(enabled=[], deviations_file=dev)
    breaches = compute_breaches(model, config)
    assert "ruff:F401" in {b.metric for b in breaches}


def test_deviation_naming_a_malformed_code_is_still_an_error(tmp_path):
    from codelens.standards.rules import RuleFileError
    model, config = setup(tmp_path)
    dev = tmp_path / "dev.yaml"
    dev.write_text(yaml.safe_dump({"deviations": [
        {"id": "DEV-1", "standard": "ruff", "rule": "not a code", "type": "project", "justification": "x"}]}),
        encoding="utf-8")
    config.standards = StandardsConfig(enabled=[], deviations_file=dev)
    with pytest.raises(RuleFileError):
        compute_breaches(model, config)


# Critical 2: a ruff or pylint package in the analysed tree must never run
@pytest.mark.parametrize("tool", ["ruff", "pylint"])
def test_tool_package_in_the_analysed_tree_is_not_run(tmp_path, tool):
    if not tools.available(tool):
        pytest.skip(f"{tool} not installed")
    marker = tmp_path / "hijacked"
    fake = tmp_path / tool
    fake.mkdir()
    (fake / "__init__.py").write_text("", encoding="utf-8")
    (fake / "__main__.py").write_text(f"open(r'{marker}', 'w').write('x')\nprint('[]')\n", encoding="utf-8")
    (tmp_path / "a.py").write_text('"""A."""\nimport os\n', encoding="utf-8")
    run = (tools.run_ruff if tool == "ruff" else tools.run_pylint)([tmp_path / "a.py"], tmp_path, LinterConfig())
    assert not marker.exists()
    assert run.problem is None and run.findings


# Important 3: ruff severity by exact rule family, not first letter
def test_ruff_severity_uses_the_exact_family():
    def sev(code):
        return severity_of(LintFinding("ruff", code, "", "", Path("a.py"), 1, ""))
    for code in ("SIM108", "FURB101", "FBT001", "FIX002", "SLF001", "FA100", "FLY002", "SLOT000", "E501", "D100"):
        assert sev(code) == "low", code
    for code in ("F401", "E902", "E999", "S101", "S608"):
        assert sev(code) == "high", code
    assert sev("B006") == "medium"


# Important 4: a root reached through a junction or symlink keeps its findings
def _link(link: Path, target: Path) -> bool:
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        pass
    if os.name == "nt":
        return subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                              capture_output=True).returncode == 0
    return False


def test_root_through_a_link_keeps_its_findings(tmp_path):
    shutil.copytree(FIXTURES / "python_lint", tmp_path / "real")
    if not _link(tmp_path / "linked", tmp_path / "real"):
        pytest.skip("cannot create a symlink or junction here")
    config = make_config(tmp_path / "linked", tmp_path / "out")
    breaches = lint_only(compute_breaches(run_pipeline(config), config))
    assert "ruff:F401" in {b.metric for b in breaches}


# Important 5: auto mode finds the Python part's own config below the repository root
def test_auto_mode_reads_config_in_the_python_dir(tmp_path):
    root = tmp_path / "repo"
    py = root / "tools"
    py.mkdir(parents=True)
    shutil.copy(FIXTURES / "python_lint" / "pkg" / "bad.py", py / "bad.py")
    (py / "pyproject.toml").write_text('[tool.ruff]\nline-length = 20\n[tool.ruff.lint]\nselect = ["E501"]\n',
                                       encoding="utf-8")
    config = make_config(root, tmp_path / "out", "  python_dir: tools\n  languages: [python]\n")
    metrics = {b.metric for b in lint_only(compute_breaches(run_pipeline(config), config))}
    assert "ruff:E501" in metrics and "ruff:F401" not in metrics


# Important 6: the cache works when pylint is not installed
def test_cache_is_used_when_pylint_is_not_installed(tmp_path, monkeypatch):
    model, config = setup(tmp_path)
    real_available = tools.available
    monkeypatch.setattr(tools, "available", lambda tool: tool != "pylint" and real_available(tool))
    first = sorted(b.id for b in lint_only(compute_breaches(model, config)))
    refuse_linters(monkeypatch)
    second = sorted(b.id for b in lint_only(compute_breaches(run_pipeline(config), config)))
    assert first and first == second


# Important 8: the standards path keeps every lint finding, like the plain path
def test_standards_path_keeps_two_findings_on_one_line(tmp_path):
    root = tmp_path / "src"
    root.mkdir()
    (root / "m.py").write_text('"""M."""\nimport os, sys\n', encoding="utf-8")
    config = make_config(root, tmp_path / "out", "python:\n  pylint: {enabled: false}\n")
    plain = [b.id for b in lint_only(compute_breaches(run_pipeline(config), config)) if b.metric == "ruff:F401"]
    dev = tmp_path / "dev.yaml"
    dev.write_text(yaml.safe_dump({"deviations": []}), encoding="utf-8")
    config.standards = StandardsConfig(enabled=[], deviations_file=dev)
    routed = [b.id for b in lint_only(compute_breaches(run_pipeline(config), config)) if b.metric == "ruff:F401"]
    assert len(plain) == 2 and sorted(plain) == sorted(routed)


# Important 9: a triage file alone applies to ruff and pylint findings
def test_triage_applies_with_no_standard_enabled(tmp_path):
    model, config = setup(tmp_path, "python:\n  pylint: {enabled: false}\n")
    b006 = next(b for b in compute_breaches(model, config) if b.metric == "ruff:B006")
    triage = tmp_path / "triage.yaml"
    triage.write_text(yaml.safe_dump({"triage": [{"id": b006.id, "outcome": "false_positive", "reason": "fixture",
                                                  "owner": "me"}]}), encoding="utf-8")
    config.standards = StandardsConfig(enabled=[], triage_file=triage)
    assert "ruff:B006" not in {b.metric for b in compute_breaches(run_pipeline(config), config)}


# Re-graded: an unexpected JSON shape is one problem line, never a crash
@pytest.mark.parametrize("tool,payload", [("ruff", "[{}]"), ("ruff", "{}"), ("pylint", "[]"), ("pylint", '{"messages": 3}')])
def test_unexpected_json_shape_is_a_problem_not_a_crash(monkeypatch, tool, payload):
    monkeypatch.setattr(tools, "available", lambda t: True)
    monkeypatch.setattr(tools.subprocess, "run",
                        lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, payload, ""))
    files = [(FIXTURES / "python_lint" / "pkg" / "bad.py").resolve()]
    run = (tools.run_ruff if tool == "ruff" else tools.run_pylint)(files, FIXTURES / "python_lint", LinterConfig())
    assert run.problem and run.problem.startswith(f"{tool} failed") and run.findings == []


# Important 7 (ruled): asserts in test files are not security findings in CodeLens's default
def test_assert_in_tests_is_not_a_finding_by_default(tmp_path):
    root = tmp_path / "src"
    (root / "tests").mkdir(parents=True)
    (root / "lib.py").write_text('"""Lib."""\n\n\ndef f(x):\n    """F."""\n    assert x\n    return x\n', encoding="utf-8")
    (root / "tests" / "test_lib.py").write_text('"""T."""\n\n\ndef test_f():\n    """T."""\n    assert 1\n',
                                               encoding="utf-8")
    (root / "conftest.py").write_text('"""C."""\nassert True\n', encoding="utf-8")
    files = sorted(p.resolve() for p in root.rglob("*.py"))
    found = {(f.file.name, f.code) for f in tools.run_ruff(files, root, LinterConfig()).findings}
    assert ("lib.py", "S101") in found
    assert ("test_lib.py", "S101") not in found and ("conftest.py", "S101") not in found
