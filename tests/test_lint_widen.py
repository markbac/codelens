"""Selected Python standards widen the ruff and pylint runs (#139 PR 3)."""

from pathlib import Path

import pytest

from codelens.config import StandardSelection, StandardsConfig, load_config
from codelens.lint import LintNeeds, lint_needs, run_linters, tools
from codelens.parser.pipeline import run_pipeline
from codelens.standards import load_standards, run_standards, select_rules
from codelens.standards.rules import RuleFileError

needs_pylint = pytest.mark.skipif(not tools.available("pylint"), reason="pylint not installed")
LONG = "x = '" + "a" * 76 + "'\n"          # 82 characters


def project(tmp_path, files=None, extra=""):
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text('"""Package."""\n', encoding="utf-8")
    body = files or {"pkg/mod.py": '"""Module."""\n\n\ndef BadName():\n    """Do it."""\n    return 1\n\n\n' + LONG}
    for name, text in body.items():
        (root / name).write_text(text, encoding="utf-8")
    cfg = root / "config.yaml"
    cfg.write_text(f"project:\n  source_dir: .\n{extra}output:\n  reports_dir: {tmp_path.as_posix()}/out/r\n"
                   f"  exports_dir: {tmp_path.as_posix()}/out/e\n  cache_dir: {tmp_path.as_posix()}/out/c\n",
                   encoding="utf-8")
    return root, load_config(cfg)


def needs_for(*selections):
    standards = load_standards([])
    return lint_needs(standards, select_rules(standards, list(selections)))


def codes(model, config, needs):
    return {(f.tool, f.code) for f in run_linters(model, config, needs).findings}


def record(monkeypatch):
    cmds = []
    real = tools._run

    def spy(cmd, root):
        cmds.append(list(cmd))
        return real(cmd, root)
    monkeypatch.setattr(tools, "_run", spy)
    return cmds


def test_needs_from_selected_rules():
    needs = needs_for(StandardSelection("pep8"))
    assert "N8" in needs.ruff and "E501" in needs.ruff and "C0103" in needs.pylint
    assert needs.line_length == 79 and needs.convention is None
    assert needs_for(StandardSelection("google-python")).line_length == 80
    assert needs_for(StandardSelection("google-python")).convention == "google"
    assert needs_for(StandardSelection("pep257")).convention == "pep257"
    assert needs_for() == LintNeeds()


def test_only_selected_rules_widen():
    needs = needs_for(StandardSelection("pep8", exclude_rules=["naming", "line-length"]))
    assert "N8" not in needs.ruff and "C0103" not in needs.pylint
    assert needs.line_length is None


def test_pep257_and_google_together_is_an_error():
    with pytest.raises(RuleFileError, match="pep257.*google-python|google-python.*pep257"):
        needs_for(StandardSelection("pep257"), StandardSelection("google-python"))


def test_pep8_adds_naming_to_the_default_rules(tmp_path):
    root, config = project(tmp_path)
    model = run_pipeline(config)
    assert ("ruff", "N802") not in codes(model, config, None)
    assert ("ruff", "N802") in codes(run_pipeline(config), config, needs_for(StandardSelection("pep8")))


def test_standard_beats_project_ignore(tmp_path):
    root, config = project(tmp_path)
    (root / "pyproject.toml").write_text('[tool.ruff.lint]\nignore = ["N", "N802"]\n', encoding="utf-8")
    found = codes(run_pipeline(config), config, needs_for(StandardSelection("pep8")))
    assert ("ruff", "N802") in found


@needs_pylint
def test_pylint_enable_beats_rcfile_disable(tmp_path):
    root, config = project(tmp_path)
    (root / ".pylintrc").write_text("[MESSAGES CONTROL]\ndisable=C0103\n", encoding="utf-8")
    found = codes(run_pipeline(config), config, needs_for(StandardSelection("pep8")))
    assert ("pylint", "C0103") in found


def test_unknown_code_is_one_warning(tmp_path, monkeypatch, capsys):
    from codelens.lint import catalogue
    real = catalogue.known_codes
    monkeypatch.setattr(catalogue, "known_codes",
                        lambda tool, cache_dir=None: (real(tool) or set()) - {"N802", "E501"} if tool == "ruff" else real(tool))
    needs = needs_for(StandardSelection("pep8"))
    assert "N802" not in needs.ruff and "N8" in needs.ruff     # a prefix stays while it covers known codes
    assert "E501" not in needs.ruff
    root, config = project(tmp_path)
    found = codes(run_pipeline(config), config, needs)
    err = capsys.readouterr().err
    assert len([ln for ln in err.splitlines() if "does not know" in ln]) == 1
    assert "E501" in err and "pep8" in err
    assert ("ruff", "N802") in found                            # N8 still selects it


def test_line_length_codelens_mode(tmp_path):
    root, config = project(tmp_path)
    assert ("ruff", "E501") in codes(run_pipeline(config), config, needs_for(StandardSelection("pep8")))
    assert ("ruff", "E501") in codes(run_pipeline(config), config, needs_for(StandardSelection("google-python")))
    root, config = project(tmp_path / "b", files={"pkg/mod.py": '"""Module."""\n' + "y = '" + "a" * 74 + "'\n"})
    found = codes(run_pipeline(config), config, needs_for(StandardSelection("google-python")))
    assert ("ruff", "E501") not in found                          # 80 characters: within 80, over 79
    assert ("ruff", "E501") in codes(run_pipeline(config), config, needs_for(StandardSelection("pep8")))


def test_project_line_length_is_kept(tmp_path):
    root, config = project(tmp_path)
    (root / "pyproject.toml").write_text("[tool.ruff]\nline-length = 120\n", encoding="utf-8")
    assert ("ruff", "E501") not in codes(run_pipeline(config), config, needs_for(StandardSelection("pep8")))


def test_google_convention_is_passed(tmp_path, monkeypatch):
    cmds = record(monkeypatch)
    root, config = project(tmp_path)
    run_linters(run_pipeline(config), config, needs_for(StandardSelection("google-python")))
    ruff = next(c for c in cmds if "check" in c)
    assert 'lint.pydocstyle.convention = "google"' in ruff and 'lint.pydocstyle.convention = "pep257"' not in ruff
    assert "line-length = 80" in ruff


def test_cache_key_changes_with_needs(tmp_path, monkeypatch):
    root, config = project(tmp_path)
    run_linters(run_pipeline(config), config, None)
    run_linters(run_pipeline(config), config, needs_for(StandardSelection("pep8")))
    assert len(list((Path(config.output.cache_dir) / "lint").glob("*.json"))) >= 2


def test_no_python_standard_no_change(tmp_path, monkeypatch):
    cmds = record(monkeypatch)
    root, config = project(tmp_path, extra="tool:\n  parse_cache: false\n")
    def runs():
        return [[a for a in c if not a.startswith("--rcfile=")] for c in cmds if "--version" not in c]
    run_linters(run_pipeline(config), config, None)
    before = runs()
    cmds.clear()
    config.standards = StandardsConfig(enabled=[StandardSelection("codelens")])
    run_standards(run_pipeline(config), config)
    assert runs() == before


def test_run_standards_passes_the_needs(tmp_path):
    root, config = project(tmp_path)
    config.standards = StandardsConfig(enabled=[StandardSelection("pep8")])
    result = run_standards(run_pipeline(config), config)
    assert any(f.metric in ("ruff:N802", "pep8:naming") for f in result.findings)
