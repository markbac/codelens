"""ruff and pylint messages as CodeLens rules (#139 PR 2)."""

from pathlib import Path

from codelens.lint.rules import (DUPLICATES, LintFinding, cwe_of, deduplicate, lint_standard, rule_for,
                                 severity_of)


def ruff(code, line=3, file="a.py", name="rule-name"):
    return LintFinding("ruff", code, name, "msg", Path(file), line, "")


def pylint(code, kind, line=3, file="a.py", name="symbol"):
    return LintFinding("pylint", code, name, "msg", Path(file), line, kind)


def test_pylint_severity():
    assert severity_of(pylint("F0001", "fatal")) == "high"
    assert severity_of(pylint("E0602", "error")) == "high"
    assert severity_of(pylint("W0612", "warning")) == "medium"
    assert severity_of(pylint("R0913", "refactor")) == "low"
    assert severity_of(pylint("C0114", "convention")) == "low"
    assert severity_of(pylint("I0011", "info")) is None


def test_ruff_severity():
    assert severity_of(ruff("F401")) == "high"
    assert severity_of(ruff("E999")) == "high"
    assert severity_of(ruff("S307")) == "high"
    assert severity_of(ruff("B006")) == "medium"
    assert severity_of(ruff("D100")) == "low"
    assert severity_of(ruff("E501")) == "low"


def test_security_cwe():
    assert cwe_of(ruff("S307")) == ["CWE-95"]
    assert cwe_of(ruff("S602")) == ["CWE-78"]
    assert cwe_of(ruff("S301")) == ["CWE-502"]
    assert cwe_of(ruff("S105")) == ["CWE-259"]
    assert cwe_of(ruff("B006")) == []
    assert cwe_of(pylint("W0123", "warning")) == []


def test_rule_for():
    b006 = rule_for(ruff("B006", name="mutable-argument-default"))
    assert b006.key == "ruff:B006" and b006.title == "mutable-argument-default"
    assert (b006.category, b006.severity, b006.check_type) == ("medium", "warning", "import")
    f401 = rule_for(ruff("F401"))
    assert (f401.category, f401.severity) == ("high", "error")
    d100 = rule_for(ruff("D100"))
    assert (d100.category, d100.severity) == ("low", "note")
    assert rule_for(ruff("S307")).cwe == ["CWE-95"]
    assert rule_for(pylint("W0612", "warning")).key == "pylint:W0612"


def test_lint_standard_holds_its_rules():
    std = lint_standard("ruff", [rule_for(ruff("B006")), rule_for(ruff("F401"))], "0.16.10")
    assert std.id == "ruff" and std.revision == "0.16.10"
    assert set(std.rules) == {"B006", "F401"} and std.categories == ["high", "medium", "low"]


def test_deduplicate_prefers_ruff():
    same = [ruff("F841"), pylint("W0612", "warning")]
    assert [f.tool for f in deduplicate(same, "ruff")] == ["ruff"]
    apart = [ruff("F841", line=3), pylint("W0612", "warning", line=4)]
    assert len(deduplicate(apart, "ruff")) == 2
    other_file = [ruff("F841"), pylint("W0612", "warning", file="b.py")]
    assert len(deduplicate(other_file, "ruff")) == 2


def test_deduplicate_prefers_pylint():
    same = [ruff("F841"), pylint("W0612", "warning")]
    assert [f.code for f in deduplicate(same, "pylint")] == ["W0612"]


def test_duplicate_table():
    for code, msg in {"F401": "W0611", "F841": "W0612", "B006": "W0102", "E999": "E0001",
                      "F821": "E0602", "S307": "W0123", "F811": "E0102", "B018": "W0104"}.items():
        assert DUPLICATES[code] == msg


def test_standard_codes_both_tools_report_are_deduplicated():
    from codelens.lint.rules import LintFinding, deduplicate

    def f(tool, code, line=3):
        return LintFinding(tool, code, "n", "m", "a.py", line, "convention")
    for ruff_code, pylint_code in [("D102", "C0116"), ("D103", "C0116"), ("E501", "C0301"), ("W291", "C0303"),
                                   ("E711", "C0121"), ("E712", "C0121"), ("E731", "C3001"), ("D100", "C0114")]:
        kept = deduplicate([f("ruff", ruff_code), f("pylint", pylint_code)], "ruff")
        assert [x.code for x in kept] == [ruff_code], (ruff_code, pylint_code)
        kept = deduplicate([f("ruff", ruff_code), f("pylint", pylint_code)], "pylint")
        assert [x.code for x in kept] == [pylint_code], (ruff_code, pylint_code)
    assert len(deduplicate([f("ruff", "D102"), f("pylint", "C0116", line=4)], "ruff")) == 2
