"""The built-in Python standards (#139 PR 3): PEP 8, PEP 257, PEP 484, Python security, Google style."""

import pytest

from codelens.lint.catalogue import known_codes
from codelens.lint.tools import available
from codelens.standards import load_standards

PY = ("pep8", "pep257", "pep484", "python-security", "google-python")


@pytest.fixture(scope="module")
def standards():
    return load_standards([])


def test_python_standards_load(standards):
    for sid in PY:
        assert standards[sid].language == "python", sid


def test_every_rule_has_notes_help_and_a_check(standards):
    for sid in PY:
        for rule in standards[sid].rules.values():
            assert rule.notes and rule.help, rule.key
            assert rule.check_type in ("import", "manual"), rule.key


def test_every_import_rule_is_mapped(standards):
    for sid in PY:
        std = standards[sid]
        targets = {rid for mapping in std.tool_map.values() for rid in mapping.values()}
        for rule in std.rules.values():
            if rule.check_type == "import":
                assert rule.id in targets, rule.key


def _covers(pattern: str, codes: set[str]) -> bool:
    prefix = pattern.rstrip("*")
    return any(c.startswith(prefix) for c in codes) if pattern.endswith("*") else pattern in codes


def test_tool_map_codes_exist(standards):
    ruff = known_codes("ruff")
    assert ruff and "N802" in ruff and "E225" not in ruff        # preview and removed rules are left out
    pylint = known_codes("pylint") if available("pylint") else None
    for sid in PY:
        for tool, mapping in standards[sid].tool_map.items():
            codes = ruff if tool == "ruff" else pylint
            if codes is None:
                continue
            for code in mapping:
                assert _covers(code, codes), f"{sid}: {tool} {code}"


def test_security_rules_carry_cwe(standards):
    std = standards["python-security"]
    for rule in std.rules.values():
        if rule.check_type == "import":
            assert rule.cwe, rule.key
    assert "CWE-89" in std.rules[std.tool_map["ruff"]["S608"]].cwe


def test_guideline_coverage(standards):
    assert {"naming", "imports", "line-length", "whitespace", "blank-lines", "indentation", "statements",
            "comparisons", "exceptions"} <= set(standards["pep8"].rules)
    assert {"docstring-present", "summary-line", "triple-double-quotes"} <= set(standards["pep257"].rules)
    assert "public-annotations" in standards["pep484"].rules
    assert "mutable-defaults" in standards["google-python"].rules


def test_no_copied_text(standards):
    for sid in PY:
        for rule in standards[sid].rules.values():
            assert len(rule.notes) <= 400 and len(rule.help) <= 400, rule.key


def test_known_codes_are_cached_by_version(tmp_path, monkeypatch):
    from codelens.lint import catalogue, tools
    catalogue._MEMO.clear()
    first = known_codes("ruff", cache_dir=tmp_path)
    assert list(tmp_path.glob("catalogue-ruff-*.json"))
    catalogue._MEMO.clear()
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: pytest.fail("ran ruff again"))
    assert known_codes("ruff", cache_dir=tmp_path) == first


def test_known_codes_missing_tool(monkeypatch):
    from codelens.lint import catalogue, tools
    catalogue._MEMO.clear()
    monkeypatch.setattr(tools, "available", lambda tool: False)
    assert known_codes("pylint") is None
    catalogue._MEMO.clear()
