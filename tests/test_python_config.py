"""Python support config (#139 PR 1): project.languages, thresholds.python and shared metric formulas."""

import math
from collections import Counter

import pytest

from codelens.config import ConfigError, load_config, thresholds_for
from codelens.metrics.formulas import halstead, maintainability_index
from codelens.model.project import FunctionMetrics, ModuleMetrics
from codelens.parser.ewp import TranslationUnit


def write_config(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


def test_python_only_config_needs_only_source_dir(tmp_path):
    cfg = write_config(tmp_path, "project:\n  source_dir: .\n  languages: [python]\n")
    assert cfg.project.languages == ["python"] and cfg.project.mode == "directory"
    assert cfg.project.python_dir is None


def test_languages_default_to_detect(tmp_path):
    cfg = write_config(tmp_path, "project:\n  source_dir: .\n")
    assert cfg.project.languages == []


def test_python_dir_is_resolved(tmp_path):
    (tmp_path / "tools").mkdir()
    cfg = write_config(tmp_path, "project:\n  source_dir: .\n  python_dir: tools\n")
    assert cfg.project.python_dir == (tmp_path / "tools").resolve()


def test_python_threshold_defaults_and_overrides(tmp_path):
    cfg = write_config(tmp_path, "project:\n  source_dir: .\nthresholds:\n  cyclomatic_complexity: 20\n"
                                 "  fan_out: 12\n  python:\n    function_loc: 60\n")
    py, c = thresholds_for(cfg, "python"), thresholds_for(cfg, "c")
    assert (c.cyclomatic_complexity, py.cyclomatic_complexity) == (20, 10)
    assert (py.function_loc, py.cognitive_complexity, py.parameter_count, py.block_depth,
            py.return_path_count) == (60, 15, 5, 4, 5)
    assert py.fan_out == 12            # no Python default: the top-level value applies
    assert c.function_loc == 100 and c.doc_coverage_min == 0.0


def test_unknown_language_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="project.languages"):
        write_config(tmp_path, "project:\n  source_dir: .\n  languages: [rust]\n")


def test_unknown_python_threshold_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="thresholds.python"):
        write_config(tmp_path, "project:\n  source_dir: .\nthresholds:\n  python:\n    cyclomatc: 3\n")


def test_language_defaults_to_c():
    assert FunctionMetrics(name="f", file=None, line=1).language == "c"
    assert ModuleMetrics(path=None).language == "c"
    tu = TranslationUnit(path=None, defines=[], include_paths=[], boundary_class=None, iar_group=None)
    assert tu.language == "c" and tu.module_name is None


def test_halstead_and_mi_formulas_match_known_values():
    h = halstead(Counter({"=": 2, "+": 1}), Counter({"a": 2, "b": 1, "1": 1}))
    assert (h["n1"], h["n2"], h["N1"], h["N2"]) == (2, 3, 3, 4)
    assert h["vocabulary"] == 5 and h["length"] == 7
    assert h["volume"] == pytest.approx(7 * math.log2(5))
    assert h["difficulty"] == pytest.approx((2 / 2) * (4 / 3))
    assert maintainability_index(0.0, 1, 1) == 100.0
    assert maintainability_index(100.0, 2, 10) == pytest.approx(
        max(0.0, (171 - 5.2 * math.log(100.0) - 0.23 * 2 - 16.2 * math.log(10)) * 100 / 171))
