"""Config for the Python linters (#139 PR 2): the python: section and the dependencies."""

from pathlib import Path

import pytest

from codelens.config import ConfigError, load_config

try:
    import tomllib
except ModuleNotFoundError:          # Python 3.10
    import tomli as tomllib


def write_config(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text("project:\n  source_dir: .\n" + text, encoding="utf-8")
    return load_config(path)


def test_defaults(tmp_path):
    py = write_config(tmp_path, "").python
    assert (py.ruff.enabled, py.ruff.rules, py.ruff.jobs) == (True, "auto", 0)
    assert (py.pylint.enabled, py.pylint.rules, py.pylint.jobs) == (True, "auto", 0)
    assert py.prefer == "ruff"


def test_section_is_read(tmp_path):
    py = write_config(tmp_path, "python:\n  ruff: {rules: codelens}\n"
                                "  pylint: {enabled: false, jobs: 2}\n  prefer: pylint\n").python
    assert py.ruff.rules == "codelens" and py.ruff.enabled
    assert py.pylint.enabled is False and py.pylint.jobs == 2
    assert py.prefer == "pylint"


def test_bad_rules_value_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match=r"python\.ruff\.rules"):
        write_config(tmp_path, "python:\n  ruff: {rules: strict}\n")


def test_bad_prefer_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match=r"python\.prefer"):
        write_config(tmp_path, "python:\n  prefer: flake8\n")


def test_unknown_key_in_python_section_warns(tmp_path):
    cfg = write_config(tmp_path, "python:\n  ruf: {}\n")
    assert any("ruf" in w for w in cfg.warnings)


def test_dependencies():
    data = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    core = " ".join(data["project"]["dependencies"])
    assert "ruff" in core and "pylint" not in core
    assert any(d.startswith("pylint") for d in data["project"]["optional-dependencies"]["python"])
