"""C-only features and C standards stay off Python files; doctor, init and the C debugging commands."""

import re
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from codelens.cli.commands import cli
from codelens.config import load_config

FIXTURES = Path(__file__).parent / "fixtures"


def write_config(root: Path, extra: str = "") -> Path:
    cfg = root / "config.yaml"
    cfg.write_text(f"project:\n  source_dir: .\n{extra}output:\n  reports_dir: {root.as_posix()}/out/reports\n"
                   f"  exports_dir: {root.as_posix()}/out/exports\n  cache_dir: {root.as_posix()}/out/cache\n",
                   encoding="utf-8")
    return cfg


def _needs_libclang():
    from codelens.libclang_locate import LibclangError, locate_libclang
    try:
        locate_libclang(None)
    except LibclangError:
        pytest.skip("needs libclang")


def test_c_standards_never_report_python_files(tmp_path):
    _needs_libclang()
    from codelens.parser.pipeline import run_pipeline
    from codelens.standards import run_standards
    root = tmp_path / "m"
    shutil.copytree(FIXTURES / "mixed_c_python", root)
    # Python lines that C source checks would flag if they read the file (magic numbers, goto-like text)
    (root / "tools" / "bad.py").write_text("def f(x):\n    return x * 1234 + 5678  # goto label;\n",
                                           encoding="utf-8")
    cfg = load_config(write_config(root, "tool:\n  target: native\nstandards:\n  enabled:\n"
                                         "    - standard: codelens\n    - standard: codelens-cstd\n"))
    model = run_pipeline(cfg, jobs=1, use_cache=False)
    from codelens.graph.engines import run_graph_engine
    from codelens.metrics.aggregates import run_aggregation
    run_aggregation(model, cfg)
    run_graph_engine(model, cfg)
    result = run_standards(model, cfg)
    assert result.findings, "the C file should still be checked"
    # ruff and pylint report Python files (PR 2); the C standards never do
    assert not [f for f in result.findings if f.file.endswith(".py") and not f.metric.startswith(("ruff:", "pylint:"))]


def test_c_only_helpers_take_a_language(tmp_path):
    from codelens.model.project import BoundaryClass, ModuleMetrics, ProjectModel
    from codelens.standards.sourcechecks import analysed_modules, first_party_files
    (tmp_path / "a.c").write_text("int a;\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("b = 1\n", encoding="utf-8")
    cfg = load_config(write_config(tmp_path))
    model = ProjectModel(ewp_path=tmp_path, configuration="x")
    model.modules = [ModuleMetrics(path=tmp_path / "a.c", boundary_class=BoundaryClass.FIRST_PARTY),
                     ModuleMetrics(path=tmp_path / "b.py", boundary_class=BoundaryClass.FIRST_PARTY,
                                   language="python")]
    assert [m.path.name for m in analysed_modules(model, cfg)] == ["a.c"]
    assert [m.path.name for m in analysed_modules(model, cfg, language="python")] == ["b.py"]
    assert [p.name for p in first_party_files(model, cfg)] == ["a.c"]


def test_python_only_report_has_no_c_sections(tmp_path, monkeypatch):
    root = tmp_path / "pkg"
    shutil.copytree(FIXTURES / "python_pkg", root)
    cfg_path = write_config(root, "  languages: [python]\n")
    monkeypatch.chdir(root)
    result = CliRunner().invoke(cli, ["report", "--config", str(cfg_path)])
    assert result.exit_code == 0, result.output
    assert "libclang" not in result.output.lower()
    html = next((root / "out" / "reports").glob("*.html")).read_text(encoding="utf-8")
    for c_only in ('id="tab-rtos"', 'id="tab-fnptrs"', 'id="pane-rtos"', 'id="pane-fnptrs"', "Include Hygiene",
                   'issue-section-title">State Machines'):
        assert c_only not in html, c_only
    assert "Documentation &bull; Python:" in html


def test_cbom_and_header_checks_skip_python(tmp_path):
    from codelens.header_checks import detect_include_cycles, top_deep_include_chains
    from codelens.model.project import BoundaryClass, ModuleMetrics, ProjectModel
    import networkx as nx
    graph = nx.DiGraph([(str(tmp_path / "a.py"), str(tmp_path / "b.py")), (str(tmp_path / "b.py"),
                                                                          str(tmp_path / "a.py"))])
    assert detect_include_cycles(graph) == []
    model = ProjectModel(ewp_path=tmp_path, configuration="x")
    model.modules = [ModuleMetrics(path=tmp_path / "a.py", boundary_class=BoundaryClass.FIRST_PARTY,
                                   language="python", include_depth=3)]
    assert top_deep_include_chains(model) == []


def test_cbom_scans_no_python_files(tmp_path):
    from codelens.cbom import _scan_files
    from codelens.parser.pipeline import read_project
    root = tmp_path / "pkg"
    shutil.copytree(FIXTURES / "python_pkg", root)
    cfg = load_config(write_config(root, "  languages: [python]\n"))
    assert _scan_files(cfg, read_project(cfg), root) == []


def test_doctor_python_only_skips_libclang(tmp_path, monkeypatch):
    import codelens.libclang_locate as locate

    def refuse(*_a, **_k):
        raise AssertionError("doctor must not look for libclang")

    monkeypatch.setattr(locate, "locate_libclang", refuse)
    root = tmp_path / "pkg"
    shutil.copytree(FIXTURES / "python_pkg", root)
    cfg = write_config(root, "  languages: [python]\n")
    result = CliRunner().invoke(cli, ["doctor", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert "Python only: libclang and C compiler checks skipped" in result.output


def test_init_python_template(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli, ["init"])
    assert result.exit_code == 0, result.output
    text = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    assert "languages: [python]" in text and "#   python:" in text
    cfg = load_config(tmp_path / "config.yaml")
    assert cfg.project.languages == ["python"]


def test_init_auto_prefers_c_build_input(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    (tmp_path / "CMakeLists.txt").write_text("project(x C)\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    CliRunner().invoke(cli, ["init"])
    assert "languages: [python]" not in (tmp_path / "config.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize("command", ["debug-parse", "dump-ast"])
def test_c_debug_commands_refuse_python_file(tmp_path, command):
    (tmp_path / "x.py").write_text("x = 1\n", encoding="utf-8")
    cfg = write_config(tmp_path, "  languages: [python]\n")
    result = CliRunner().invoke(cli, [command, "--config", str(cfg), "--file", "x.py"])
    assert result.exit_code == 2
    assert "only for C and C++ files" in result.output


def test_doctor_lists_python_linters(tmp_path, monkeypatch):
    import codelens.lint.tools as tools
    root = tmp_path / "pkg"
    shutil.copytree(FIXTURES / "python_pkg", root)
    out = CliRunner().invoke(cli, ["doctor", "--config", str(write_config(root, "  languages: [python]\n"))]).output
    assert re.search(r"ruff \d+\.\d+", out), out
    assert re.search(r"pylint (\d+\.\d+|not installed \(pip install codelens\[python\]\))", out), out
    monkeypatch.setattr(tools, "available", lambda tool: tool != "pylint")
    out = CliRunner().invoke(cli, ["doctor", "--config", str(write_config(root, "  languages: [python]\n"))]).output
    assert "pylint not installed (pip install codelens[python])" in out


def test_doctor_c_only_does_not_list_python_linters(tmp_path):
    (tmp_path / "a.c").write_text("int a;\n", encoding="utf-8")
    out = CliRunner().invoke(cli, ["doctor", "--config", str(write_config(tmp_path, "  languages: [c]\n"))]).output
    assert "ruff" not in out and "pylint" not in out
