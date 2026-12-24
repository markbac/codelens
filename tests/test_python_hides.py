"""python-hides: noqa and pylint: disable comments that may hide a finding (#139 PR 3)."""

import shutil
from pathlib import Path

import pytest

from codelens.config import StandardSelection, StandardsConfig, load_config
from codelens.parser.pipeline import run_pipeline
from codelens.standards import load_standards, run_standards
from codelens.standards.pyhides import analyse_python

FIXTURES = Path(__file__).parent / "fixtures"


def found(src: str) -> list[tuple[int, str]]:
    return sorted(analyse_python(src))


def test_bare_noqa():
    assert found("import os  # noqa\n") == [(1, "bare-noqa")]
    assert found("import os  # NOQA:\n") == [(1, "bare-noqa")]
    assert found("import os  # noqa: F401\n") == [(1, "noqa-without-deviation")]


def test_noqa_with_deviation_reference_is_not_reported():
    src = "# DEV-012 approved: kept for plugins\n" + "x = 1\n" * 9 + "import os  # noqa: F401\n"
    assert found(src) == []
    far = "# DEV-012 approved\n" + "x = 1\n" * 16 + "import os  # noqa: F401\n"
    assert found(far) == [(18, "noqa-without-deviation")]
    assert found("import os  # noqa: F401  deviation record 7\n") == []


def test_noqa_in_a_string_is_not_a_suppression():
    src = 's = "# noqa"\n\n\ndef f():\n    """Use # noqa: F401 or # pylint: disable=W0612 sparingly."""\n    return s\n'
    assert found(src) == []


def test_pylint_disable_line_and_block():
    src = "import os\n\n\ndef f():\n    x = 1  # pylint: disable=W0612\n    # pylint: disable-next=unused-variable\n    y = 2\n"
    assert found(src) == [(5, "pylint-disable-without-deviation"), (6, "pylint-disable-without-deviation")]


@pytest.mark.parametrize("src, line", [
    ("# ruff: noqa\nimport os\n", 1),
    ("# ruff: noqa: F401\nimport os\n", 1),
    ("#!/usr/bin/env python\n# flake8: noqa\nimport os\n", 2),
    ('"""Module."""\n# pylint: disable=missing-function-docstring\nimport os\n', 2),
    ("import os\n# pylint: skip-file\n", 2),
])
def test_file_wide_suppression(src, line):
    assert found(src) == [(line, "file-wide-suppression")]


def test_module_disable_after_code_is_not_file_wide():
    assert found("import os\n# pylint: disable=W0611\n") == [(2, "pylint-disable-without-deviation")]


def test_bare_type_ignore():
    assert found("x: int = 'a'  # type: ignore\n") == [(1, "bare-type-ignore")]
    assert found("x: int = 'a'  # type: ignore[assignment]\n") == []
    assert found("x: int = 'a'  # pyright: ignore\n") == [(1, "bare-type-ignore")]


def test_two_directives_in_one_comment():
    assert found("x = f()  # noqa: E501  # type: ignore\n") == [(1, "bare-type-ignore"), (1, "noqa-without-deviation")]


def test_tokenize_error_is_skipped():
    assert found('s = """unterminated\n') == []
    assert found("def f(:\n  # noqa\n") in ([], [(2, "bare-noqa")])   # either way, no crash


def test_python_hides_standard_loads():
    std = load_standards([])["python-hides"]
    assert std.language == "python"
    assert {r.id: r.category for r in std.rules.values()} == {
        "PYHIDE-1": "high", "PYHIDE-2": "medium", "PYHIDE-3": "medium", "PYHIDE-4": "high", "PYHIDE-5": "low"}
    assert all(r.language == "python" for r in std.rules.values())


def test_python_hides_never_reads_c(tmp_path):
    shutil.copytree(FIXTURES / "mixed_c_python", tmp_path / "src")
    root = tmp_path / "src"
    (root / "tools" / "gen.py").write_text((root / "tools" / "gen.py").read_text(encoding="utf-8")
                                           + "\nimport os  # noqa\n", encoding="utf-8")
    (root / "src" / "drv.c").write_text((root / "src" / "drv.c").read_text(encoding="utf-8")
                                        + "\n/* # noqa */ int extra_n(void) { return (int)1u; }\n", encoding="utf-8")
    cfg = root / "config.yaml"
    cfg.write_text(f"project:\n  source_dir: .\n  languages: [c, python]\noutput:\n  reports_dir: {tmp_path.as_posix()}/o/r\n"
                   f"  exports_dir: {tmp_path.as_posix()}/o/e\n  cache_dir: {tmp_path.as_posix()}/o/c\n", encoding="utf-8")
    config = load_config(cfg)
    config.standards = StandardsConfig(enabled=[StandardSelection("python-hides"), StandardSelection("codelens-hides")])
    result = run_standards(run_pipeline(config), config)
    py = [f for f in result.findings if f.metric.startswith("python-hides:")]
    assert [(f.file, f.metric) for f in py] == [("tools/gen.py", "python-hides:PYHIDE-1")]
    assert not [f for f in result.findings if f.metric.startswith("codelens-hides:") and f.file.endswith(".py")]
