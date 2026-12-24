"""Fixes from the whole-branch review of the Python standards (#139 PR 3)."""

import json

from test_lint_widen import needs_for, project

from codelens.baseline import compute_breaches
from codelens.config import StandardSelection, StandardsConfig
from codelens.parser.pipeline import run_pipeline
from codelens.standards import run_standards
from codelens.standards.matrix import build_matrix

SRC = '"""Module."""\n\n\ndef BadName(cur, s):\n    """Run it."""\n    return cur.execute("SELECT * FROM t WHERE a = %s" % s)\n'


def test_findings_file_keeps_tool_code(tmp_path):
    # I-1: pr-check --current reads breaches back from a findings file
    from codelens.identity import match_findings
    from codelens.pr_check import breaches_from_entries
    root, config = project(tmp_path, files={"pkg/mod.py": SRC})
    (root / "ruff.toml").write_text('[lint]\nextend-select = ["N"]\n', encoding="utf-8")   # the project checks names
    base = [b.to_dict() for b in compute_breaches(run_pipeline(config), config) if b.metric == "ruff:N802"]
    assert base
    for e in base:
        e["id"] = "old/" + e["id"]
    config.standards = StandardsConfig(enabled=[StandardSelection("pep8")])
    cur = [b for b in compute_breaches(run_pipeline(config), config) if b.tool_code == "ruff:N802"]
    back = breaches_from_entries([json.loads(json.dumps(b.to_dict())) for b in cur])
    assert back[0].tool_code == "ruff:N802"
    assert [m.status for m in match_findings(back, base).matches] == ["moved"]


def test_security_findings_keep_error_level(tmp_path):
    # I-2: S608 is high (error) as a ruff finding and must stay an error under python-security
    from codelens.output.reporters import severity_for
    from codelens.output.sarif import result_level
    root, config = project(tmp_path, files={"pkg/mod.py": SRC})
    config.standards = StandardsConfig(enabled=[StandardSelection("python-security")])
    [b] = [b for b in compute_breaches(run_pipeline(config), config) if b.tool_code == "ruff:S608"]
    assert b.metric == "python-security:sql-injection"
    assert result_level(b) == "error" and severity_for(b) == "critical"


def test_rule_whose_codes_were_all_dropped_is_not_assessed(tmp_path, monkeypatch):
    # I-3
    from codelens.lint import catalogue
    real = catalogue.known_codes
    monkeypatch.setattr(catalogue, "known_codes", lambda tool, cache_dir=None:
                        {c for c in (real(tool) or set()) if not c.startswith("E74")} if tool == "ruff" else real(tool))
    root, config = project(tmp_path, files={"pkg/mod.py": SRC})
    config.standards = StandardsConfig(enabled=[StandardSelection("pep8")])
    rows = build_matrix(run_standards(run_pipeline(config), config))
    row = next(r for r in rows if r["standard"] == "pep8" and r["id"] == "ambiguous-names")
    assert row["status"] == "not assessed" and "not run" in row["checked_by"]
    naming = next(r for r in rows if r["standard"] == "pep8" and r["id"] == "naming")
    assert naming["status"] == "violated"


def test_listing_failure_keeps_the_ruff_run(tmp_path, monkeypatch, capsys):
    # M-3: codes that cannot be checked are not sent, so ruff still runs and reports its defaults
    from codelens.lint import catalogue, run_linters
    monkeypatch.setattr(catalogue, "known_codes", lambda tool, cache_dir=None: None)
    needs = needs_for(StandardSelection("pep8"))
    assert needs.ruff == () and any("could not list" in u for u in needs.unknown)
    root, config = project(tmp_path, files={"pkg/mod.py": SRC})
    found = {f.code for f in run_linters(run_pipeline(config), config, needs).findings}
    assert "S608" in found


def test_listing_has_a_timeout(monkeypatch):
    from codelens.lint import catalogue, tools
    seen = {}

    def fake(cmd, **kw):
        seen.update(kw)
        raise tools.subprocess.TimeoutExpired(cmd, kw.get("timeout"))
    monkeypatch.setattr(tools.subprocess, "run", fake)
    assert catalogue._list("ruff") is None and seen.get("timeout")
