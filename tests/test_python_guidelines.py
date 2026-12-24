"""Lint findings reported under the guideline that covers them, old names kept (#139 PR 3)."""

import json

import pytest
import yaml
from test_lint_widen import project

from codelens.baseline import compute_breaches, diff_against_baseline
from codelens.config import StandardSelection, StandardsConfig
from codelens.lint import tools
from codelens.parser.pipeline import run_pipeline
from codelens.standards import run_standards
from codelens.standards.matrix import build_matrix

needs_pylint = pytest.mark.skipif(not tools.available("pylint"), reason="pylint not installed")
SRC = ('"""Module."""\n\n\ndef BadName(a, b=[]):\n    """Do it."""\n    x = a == None\n    return x, b\n\n\n'
       'def ok(c,d):\n    """Two whitespace findings on one line are reported as two."""\n    return c\n\n\n'
       'def helper():\n    return 1\n')


def with_standards(tmp_path, *selections, dev=None, files=None):
    root, config = project(tmp_path, files=files or {"pkg/mod.py": SRC})
    config.standards = StandardsConfig(enabled=list(selections), deviations_file=dev)
    return root, config


def findings(config):
    return compute_breaches(run_pipeline(config), config)


def by_tool_code(breaches, code):
    return [b for b in breaches if (b.tool_code or b.metric) == code]


def test_naming_finding_is_reported_under_pep8(tmp_path):
    root, config = with_standards(tmp_path, StandardSelection("pep8"))
    [b] = by_tool_code(findings(config), "ruff:N802")
    assert (b.metric, b.tool_code, b.category) == ("pep8:naming", "ruff:N802", "required")
    assert b.description.startswith("N802 ")
    assert b.to_dict()["tool_code"] == "ruff:N802"


def test_uncovered_code_stays_a_tool_finding(tmp_path):
    root, config = with_standards(tmp_path, StandardSelection("pep257"))
    [b] = [b for b in findings(config) if b.metric == "ruff:B006"]
    assert b.tool_code is None and "tool_code" not in b.to_dict()


def test_no_churn_when_a_standard_is_turned_on(tmp_path):
    root, config = project(tmp_path, files={"pkg/mod.py": SRC})
    before = [b for b in findings(config) if b.kind == "rule"]
    baseline = {b.id: b.to_dict() for b in before}
    config.standards = StandardsConfig(enabled=[StandardSelection("pep257")])
    after = [b for b in findings(config) if b.kind == "rule"]
    moved = [b for b in after if b.tool_code]
    assert moved, "pep257 should take over the D findings"
    assert {b.id for b in moved} <= set(baseline)
    new, _ = diff_against_baseline([b for b in after if b.id in baseline or not b.tool_code], baseline)
    assert new == []
    # and back: a baseline written with the standard on matches when it is turned off
    baseline = {b.id: json.loads(json.dumps(b.to_dict())) for b in after}
    config.standards = StandardsConfig(enabled=[])
    off = [b for b in findings(config) if b.kind == "rule" and b.metric.startswith("ruff:D")]
    assert diff_against_baseline(off, baseline)[0] == []


def test_moved_finding_matches_across_names(tmp_path):
    from codelens.identity import match_findings
    root, config = project(tmp_path, files={"pkg/mod.py": SRC})
    base = [b.to_dict() for b in findings(config) if b.metric == "ruff:D103"]
    config.standards = StandardsConfig(enabled=[StandardSelection("pep257")])
    cur = [b for b in findings(config) if b.tool_code == "ruff:D103"]
    for e in base:
        e["id"] = "elsewhere.py:" + e["id"]          # as if the file had been renamed
    assert cur and base
    result = match_findings(cur, base)
    assert [m.status for m in result.matches] == ["moved"]


def write_dev(tmp_path, standard, rule):
    dev = tmp_path / "dev.yaml"
    dev.write_text(yaml.safe_dump({"deviations": [{
        "id": "DEV-1", "standard": standard, "rule": rule, "type": "project", "justification": "fixture",
        "scope": {"paths": ["pkg/mod.py"]}}]}), encoding="utf-8")
    return dev


@pytest.mark.parametrize("standard, rule", [("ruff", "N802"), ("pep8", "naming")])
def test_deviation_by_either_name_covers_it(tmp_path, standard, rule):
    root, config = with_standards(tmp_path, StandardSelection("pep8"), dev=write_dev(tmp_path, standard, rule))
    result = run_standards(run_pipeline(config), config)
    assert [f for f, d in result.deviated if f.tool_code == "ruff:N802"]
    assert not by_tool_code(result.findings, "ruff:N802")


def test_two_codes_on_one_line_are_two_findings(tmp_path):
    root, config = with_standards(tmp_path, StandardSelection("pep8"))
    found = findings(config)
    line6 = [b for b in found if b.metric == "pep8:comparisons" and b.line == 6]
    assert len(line6) == 1                                      # E711, pylint's C0121 de-duplicated
    pairs = {(b.tool_code, b.line) for b in found if b.metric.startswith("pep8:")}
    assert ("ruff:N802", 4) in pairs and ("ruff:E711", 6) in pairs


def test_first_enabled_standard_wins(tmp_path):
    root, config = with_standards(tmp_path, StandardSelection("pep8"), StandardSelection("google-python"))
    assert by_tool_code(findings(config), "ruff:N802")[0].metric == "pep8:naming"
    root, config = with_standards(tmp_path / "b", StandardSelection("google-python"), StandardSelection("pep8"))
    assert by_tool_code(findings(config), "ruff:N802")[0].metric == "google-python:naming"


def test_matrix_for_python_fixture(tmp_path):
    root, config = with_standards(tmp_path, StandardSelection("pep8"), StandardSelection("pep484"))
    result = run_standards(run_pipeline(config), config)
    rows = [r for r in build_matrix(result) if r["standard"] in ("pep8", "pep484")]
    counts: dict = {}
    for f in result.findings:
        counts[f.metric] = counts.get(f.metric, 0) + 1
    for r in rows:
        key = f"{r['standard']}:{r['id']}"
        if r["status"] == "manual review":
            continue
        assert r["status"] in ("violated", "no findings", "deviated"), r
        assert r["checked_by"] in ("ruff", "pylint", "pylint+ruff", "ruff+pylint"), r
        assert r["violations"] == counts.get(key, 0), r
    naming = next(r for r in rows if r["id"] == "naming")
    assert naming["status"] == "violated"
    assert next(r for r in rows if r["id"] == "ambiguous-names")["status"] == "no findings"
    assert not [r for r in build_matrix(result) if r["standard"] == "ruff" and r["id"] == "N802"]


def test_rule_with_no_tool_run_is_not_assessed(tmp_path, monkeypatch):
    root, config = with_standards(tmp_path, StandardSelection("pep8"))
    config.python.ruff.enabled = False
    config.python.pylint.enabled = False
    rows = build_matrix(run_standards(run_pipeline(config), config))
    naming = next(r for r in rows if r["standard"] == "pep8" and r["id"] == "naming")
    assert naming["status"] == "not assessed" and "not run" in naming["checked_by"]


def test_sarif_has_tool_code(tmp_path):
    from codelens.output.sarif import generate_sarif_report
    root, config = with_standards(tmp_path, StandardSelection("pep8"))
    doc = generate_sarif_report(run_pipeline(config), config)
    results = doc["runs"][0]["results"]
    naming = [r for r in results if r["ruleId"] == "pep8:naming"]
    assert naming and naming[0]["properties"]["toolCode"] == "ruff:N802"
