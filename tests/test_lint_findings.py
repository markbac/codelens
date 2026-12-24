"""ruff and pylint findings in the gate, standards, outputs and cache (#139 PR 2)."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from codelens.baseline import compute_breaches
from codelens.config import StandardsConfig, load_config
from codelens.lint import tools
from codelens.parser.pipeline import run_pipeline

FIXTURES = Path(__file__).parent / "fixtures"
needs_pylint = pytest.mark.skipif(not tools.available("pylint"), reason="pylint not installed")


def setup(tmp_path, fixture="python_lint", extra=""):
    shutil.copytree(FIXTURES / fixture, tmp_path / "src")
    root = tmp_path / "src"
    cfg = root / "config.yaml"
    cfg.write_text(f"project:\n  source_dir: .\n{extra}output:\n  reports_dir: {tmp_path.as_posix()}/out/reports\n"
                   f"  exports_dir: {tmp_path.as_posix()}/out/exports\n  cache_dir: {tmp_path.as_posix()}/out/cache\n",
                   encoding="utf-8")
    config = load_config(cfg)
    return run_pipeline(config), config


def fresh_model(config):
    return run_pipeline(config)


def lint_breaches(breaches, prefix=("ruff:", "pylint:")):
    return [b for b in breaches if b.metric.startswith(prefix)]


def refuse_linters(monkeypatch):
    real = subprocess.run

    def guard(cmd, *a, **k):
        if any(part in ("ruff", "pylint") for part in cmd):
            raise AssertionError(f"a linter ran: {cmd}")
        return real(cmd, *a, **k)

    monkeypatch.setattr(tools.subprocess, "run", guard)


def test_findings_are_breaches_without_standards(tmp_path):
    model, config = setup(tmp_path)
    found = {(b.metric, b.file, b.function) for b in lint_breaches(compute_breaches(model, config))}
    assert ("ruff:B006", "pkg/bad.py", "f") in found
    assert ("ruff:F401", "pkg/bad.py", None) in found
    b006 = next(b for b in compute_breaches(model, config) if b.metric == "ruff:B006")
    assert b006.kind == "rule" and b006.category == "medium" and b006.id and b006.line == 5
    assert "mutable" in b006.description.lower()


@needs_pylint
def test_ruff_copy_is_kept_when_both_report_it(tmp_path):
    model, config = setup(tmp_path)
    metrics = [b.metric for b in lint_breaches(compute_breaches(model, config)) if b.file == "pkg/bad.py"]
    assert "ruff:F841" in metrics and "pylint:W0612" not in metrics
    assert "pylint:W0613" in metrics            # only pylint reports the unused argument


def test_findings_go_through_standards_when_enabled(tmp_path):
    model, config = setup(tmp_path)
    dev = tmp_path / "dev.yaml"
    dev.write_text(yaml.safe_dump({"deviations": [{
        "id": "DEV-1", "standard": "ruff", "rule": "B006", "type": "project", "justification": "fixture",
        "scope": {"paths": ["pkg/bad.py"]}}]}), encoding="utf-8")
    config.standards = StandardsConfig(enabled=[], deviations_file=dev)
    from codelens.standards import run_standards
    result = run_standards(model, config)
    assert "ruff:B006" not in {b.metric for b in result.findings}
    assert "ruff:B006" in {b.metric for b, _ in result.deviated}
    assert "ruff:F401" in {b.metric for b in result.findings}
    assert result.sources["ruff:F401"] == {"ruff"}
    assert "ruff:B006" not in {b.metric for b in compute_breaches(model, config)}


def test_sarif_carries_rule_and_cwe(tmp_path):
    from codelens.output.sarif import generate_sarif_report
    model, config = setup(tmp_path)
    run = generate_sarif_report(model, config)["runs"][0]
    rule = next(r for r in run["tool"]["driver"]["rules"] if r["id"] == "ruff:S307")
    assert rule["properties"]["cwe"] == ["CWE-95"] and rule["properties"]["standard"] == "ruff"
    levels = {r["ruleId"]: r["level"] for r in run["results"]}
    assert levels["ruff:S307"] == "error" and levels["ruff:B006"] == "warning" and levels["ruff:D103"] == "note"


def test_c_only_project_runs_no_linter(tmp_path, monkeypatch):
    refuse_linters(monkeypatch)
    model, config = setup(tmp_path, fixture="doc_c")
    assert lint_breaches(compute_breaches(model, config)) == []


def test_second_run_uses_the_cache(tmp_path, monkeypatch):
    model, config = setup(tmp_path)
    first = sorted(b.id for b in lint_breaches(compute_breaches(model, config)))
    refuse_linters(monkeypatch)
    second = sorted(b.id for b in lint_breaches(compute_breaches(fresh_model(config), config)))
    assert first and first == second


def test_cache_misses_when_a_file_changes(tmp_path):
    model, config = setup(tmp_path)
    compute_breaches(model, config)
    bad = tmp_path / "src" / "pkg" / "bad.py"
    bad.write_text(bad.read_text(encoding="utf-8").replace("import os\n", "import os\nimport json\n"),
                   encoding="utf-8")
    found = {(b.metric, b.line) for b in lint_breaches(compute_breaches(fresh_model(config), config))}
    assert ("ruff:F401", 3) in found


def test_problem_line_and_run_continues(tmp_path, monkeypatch, capsys):
    model, config = setup(tmp_path, extra="python:\n  pylint: {enabled: false}\n")
    real = subprocess.run

    def ruff_fails(cmd, *a, **k):
        if "ruff" in cmd and "check" in cmd:
            return subprocess.CompletedProcess(cmd, 2, "", "error: ruff exploded\n")
        return real(cmd, *a, **k)

    monkeypatch.setattr(tools.subprocess, "run", ruff_fails)
    breaches = compute_breaches(model, config)
    compute_breaches(model, config)                      # memoised: the line is printed once
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert out.count("ruff failed") == 1 and "ruff exploded" in out
    assert lint_breaches(breaches) == [] and isinstance(breaches, list)


@needs_pylint
def test_one_tool_failing_keeps_the_other(tmp_path, monkeypatch, capsys):
    model, config = setup(tmp_path)
    real = subprocess.run

    def ruff_fails(cmd, *a, **k):
        if "ruff" in cmd and "check" in cmd:
            return subprocess.CompletedProcess(cmd, 2, "", "boom\n")
        return real(cmd, *a, **k)

    monkeypatch.setattr(tools.subprocess, "run", ruff_fails)
    metrics = {b.metric for b in lint_breaches(compute_breaches(model, config))}
    assert "pylint:W0612" in metrics and not any(m.startswith("ruff:") for m in metrics)


def test_disabled_tool_does_not_run(tmp_path, monkeypatch):
    model, config = setup(tmp_path, extra="python:\n  ruff: {enabled: false}\n  pylint: {enabled: false}\n")
    refuse_linters(monkeypatch)
    assert lint_breaches(compute_breaches(model, config)) == []


def test_finding_outside_the_model_is_dropped(tmp_path):
    model, config = setup(tmp_path, extra="scope:\n  exclude: ['my dir/*']\n")
    files = {b.file for b in lint_breaches(compute_breaches(model, config))}
    assert files and not any(f.startswith("my dir") for f in files)


def test_missing_pylint_line_keeps_the_install_hint(tmp_path, monkeypatch, capsys):
    model, config = setup(tmp_path, extra="python:\n  ruff: {enabled: false}\n")
    monkeypatch.setattr(tools, "available", lambda tool: False)
    compute_breaches(model, config)
    captured = capsys.readouterr()
    assert "pylint not installed: pip install codelens[python]" in captured.out + captured.err
