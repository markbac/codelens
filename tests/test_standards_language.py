"""Standards carry a language (#139 PR 3): C standards never report Python files and back."""

from click.testing import CliRunner

import pytest

from codelens.baseline import Breach
from codelens.standards import StandardsResult, load_standards
from demo_standard import DEMO_DIR
from codelens.standards.matrix import build_matrix
from codelens.standards.rules import RuleFileError, load_standard_file

PY_STD = """schema_version: 1
standard: {id: tiny-py, name: Tiny Python, revision: "1", language: python, categories: [required]}
rules:
  - {id: R1, kind: rule, title: t, category: required, decidable: true, scope: single-tu, check: {type: manual}}
"""


def rule_file(tmp_path, text, name="std.yaml"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_language_defaults_to_c(tmp_path):
    std = load_standard_file(rule_file(tmp_path, PY_STD.replace("language: python, ", "")))
    assert std.language == "c"


def test_python_language_is_read(tmp_path):
    assert load_standard_file(rule_file(tmp_path, PY_STD)).language == "python"


def test_unknown_language_is_a_rule_file_error(tmp_path):
    with pytest.raises(RuleFileError, match="language"):
        load_standard_file(rule_file(tmp_path, PY_STD.replace("language: python", "language: rust")))


def test_builtin_c_standards_are_c():
    for std in load_standards([DEMO_DIR]).values():
        if std.id not in {"pep8", "pep257", "pep484", "python-security", "google-python", "python-hides"}:
            assert std.language == "c", std.id


def finding(metric, file):
    return Breach("", "rule", file, metric, 1.0, 0.0, line=1, category="required", description="t")


def test_findings_for_language_drops_cross_language_findings(tmp_path):
    from codelens.standards import findings_for_language
    standards = {**load_standards([DEMO_DIR]), "tiny-py": load_standard_file(rule_file(tmp_path, PY_STD))}
    kept = findings_for_language([finding("demo-c:heap", "src/a.c"), finding("demo-c:heap", "tools/g.py"),
                                  finding("tiny-py:R1", "tools/g.py"), finding("tiny-py:R1", "src/a.c"),
                                  finding("ruff:F401", "tools/g.py")], standards)
    assert [(f.metric, f.file) for f in kept] == [("demo-c:heap", "src/a.c"), ("tiny-py:R1", "tools/g.py"),
                                                  ("ruff:F401", "tools/g.py")]


def result_with(standards, rules, languages):
    return StandardsResult(standards, rules, languages=set(languages))


def test_matrix_rows_show_language(tmp_path):
    standards = {**load_standards([DEMO_DIR]), "tiny-py": load_standard_file(rule_file(tmp_path, PY_STD))}
    rows = build_matrix(result_with(standards, [standards["codelens"].rules[next(iter(standards["codelens"].rules))],
                                                standards["tiny-py"].rules["R1"]], {"c"}))
    assert [r["language"] for r in rows] == ["c", "python"]


def test_standard_for_a_language_with_no_files_is_not_assessed(tmp_path):
    standards = {**load_standards([DEMO_DIR]), "tiny-py": load_standard_file(rule_file(tmp_path, PY_STD))}
    c_rule = standards["codelens"].rules[next(iter(standards["codelens"].rules))]
    rows = build_matrix(result_with(standards, [standards["tiny-py"].rules["R1"], c_rule], {"c"}))
    assert (rows[0]["status"], rows[0]["checked_by"]) == ("not assessed", "no Python files")
    rows = build_matrix(result_with(standards, [standards["tiny-py"].rules["R1"], c_rule], {"python"}))
    assert (rows[1]["status"], rows[1]["checked_by"]) == ("not assessed", "no C files")
    assert rows[0]["status"] == "manual review"


def test_markdown_matrix_names_the_language(tmp_path):
    from codelens.standards.matrix import render_markdown
    standards = {**load_standards([DEMO_DIR]), "tiny-py": load_standard_file(rule_file(tmp_path, PY_STD))}
    text = render_markdown(result_with(standards, [standards["tiny-py"].rules["R1"]], {"python"}))
    assert "## Tiny Python (1), Python" in text


def test_standards_list_shows_language():
    from codelens.cli.commands import cli
    out = CliRunner().invoke(cli, ["standards", "list"]).output
    assert "Language" in out
