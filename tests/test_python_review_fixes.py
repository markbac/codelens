"""Findings from the whole-branch review of Python PR 1, each pinned by a test."""

import shutil
import time
from pathlib import Path

import pytest

from codelens.config import load_config
from codelens.parser.pipeline import run_pipeline

FIXTURES = Path(__file__).parent / "fixtures"


def config_for(root: Path, extra: str = ""):
    cfg = root / "config.yaml"
    cfg.write_text(f"project:\n  source_dir: .\n{extra}output:\n  reports_dir: {root.as_posix()}/out/reports\n"
                   f"  exports_dir: {root.as_posix()}/out/exports\n  cache_dir: {root.as_posix()}/out/cache\n",
                   encoding="utf-8")
    return load_config(cfg)


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def _graph_model(root: Path, files: dict[str, str]):
    from codelens.graph.engines import run_graph_engine
    from codelens.metrics.aggregates import run_aggregation
    _write(root, files)
    cfg = config_for(root, "  languages: [python]\n")
    model = run_pipeline(cfg, jobs=1, use_cache=False)
    run_aggregation(model, cfg)
    run_graph_engine(model, cfg)
    return model


def _fn(model, file_name: str, name: str):
    return next(f for f in model.all_functions() if f.file.name == file_name and f.name == name)


# Important 1: Python functions in different modules are different call-graph nodes

def test_same_private_name_in_two_modules_stays_separate(tmp_path):
    model = _graph_model(tmp_path, {
        "one.py": "def _helper():\n    return 1\n\n\ndef main():\n    return _helper()\n",
        "two.py": "def _helper():\n    return 2\n\n\ndef main():\n    return 0\n",
    })
    assert _fn(model, "one.py", "_helper").fan_in == 1
    assert _fn(model, "two.py", "_helper").fan_in == 0
    assert [f.file.name for f in model.dead_candidates] == ["two.py"]
    assert not model._module_dep_graph.has_edge(str(tmp_path / "one.py"), str(tmp_path / "two.py"))


def test_calls_resolve_through_imports(tmp_path):
    model = _graph_model(tmp_path, {
        "pkg/__init__.py": "",
        "pkg/util.py": "def area(x):\n    return x\n\n\ndef scale(x):\n    return x\n",
        "pkg/other.py": "def area(x):\n    return -x\n",
        "app.py": "from pkg.util import area\nfrom pkg import util\nimport pkg.other\n\n\n"
                  "def run():\n    return area(1) + util.scale(2) + pkg.other.area(3)\n",
    })
    assert _fn(model, "util.py", "area").fan_in == 1
    assert _fn(model, "util.py", "scale").fan_in == 1
    assert _fn(model, "other.py", "area").fan_in == 1
    assert model._module_dep_graph.has_edge(str(tmp_path / "app.py"), str(tmp_path / "pkg" / "util.py"))


# Important 3: closures and decorator wrappers are not dead code

def test_nested_functions_are_not_dead_code(tmp_path):
    model = _graph_model(tmp_path, {
        "d.py": "def logged(fn):\n    def wrapper(*a):\n        return fn(*a)\n    return wrapper\n\n\n"
                "def _unused():\n    return 1\n\n\nclass K:\n    def _hidden(self):\n        return 2\n",
    })
    assert sorted(f.name for f in model.dead_candidates) == ["K._hidden", "_unused"]


# Important 2: the architecture model and brief see C only

def test_brief_does_not_merge_c_and_python_functions(tmp_path):
    from codelens.libclang_locate import LibclangError, locate_libclang
    try:
        locate_libclang(None)
    except LibclangError:
        pytest.skip("needs libclang")
    from codelens.brief.build import build_brief
    from codelens.graph.engines import run_graph_engine
    from codelens.metrics.aggregates import run_aggregation
    root = tmp_path / "m"
    shutil.copytree(FIXTURES / "mixed_c_python", root)
    cfg = config_for(root, "tool:\n  target: native\n")
    model = run_pipeline(cfg, jobs=1, use_cache=False)
    run_aggregation(model, cfg)
    run_graph_engine(model, cfg)
    brief = build_brief(model, cfg)
    text = repr(brief)
    assert "gen.py" not in text and "def init" not in text
    assert any(m.language == "python" for m in model.modules)      # the model itself is untouched


def test_c_view_keeps_only_c_modules(tmp_path):
    from codelens.model.project import BoundaryClass, FunctionMetrics, ModuleMetrics, ProjectModel
    model = ProjectModel(ewp_path=tmp_path, configuration="x")
    model.modules = [
        ModuleMetrics(path=tmp_path / "a.c", boundary_class=BoundaryClass.FIRST_PARTY,
                      functions=[FunctionMetrics(name="init", file=tmp_path / "a.c", line=1)]),
        ModuleMetrics(path=tmp_path / "b.py", boundary_class=BoundaryClass.FIRST_PARTY, language="python",
                      functions=[FunctionMetrics(name="init", file=tmp_path / "b.py", line=1, language="python")]),
    ]
    view = model.for_language("c")
    assert [m.path.name for m in view.modules] == ["a.c"]
    assert [f.file.name for f in view.all_functions()] == ["a.c"]
    assert len(model.modules) == 2


# Important 4: displays use the language's thresholds, like the breach gate

def test_console_and_html_counts_use_python_thresholds(tmp_path, capsys):
    from codelens.metrics.limits import breach_count, display_thresholds
    from codelens.model.project import FunctionMetrics
    cfg = config_for(tmp_path)
    py = [FunctionMetrics(name="p", file=tmp_path / "a.py", line=1, cyclomatic_complexity=12, language="python")]
    assert display_thresholds(cfg, py).cyclomatic_complexity == 10
    assert breach_count(cfg, py, "cyclomatic_complexity", "cyclomatic_complexity") == 1
    mixed = py + [FunctionMetrics(name="c", file=tmp_path / "a.c", line=1, cyclomatic_complexity=12)]
    assert display_thresholds(cfg, mixed).cyclomatic_complexity == 15
    assert breach_count(cfg, mixed, "cyclomatic_complexity", "cyclomatic_complexity") == 1


def test_python_report_summary_counts_the_python_breach(tmp_path, capsys):
    from codelens.metrics.aggregates import run_aggregation
    from codelens.output.console import print_summary
    branches = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(3, 14))
    _write(tmp_path, {"c.py": f"def busy(x):\n{branches}    return 0\n"})
    cfg = config_for(tmp_path, "  languages: [python]\n")
    model = run_pipeline(cfg, jobs=1, use_cache=False)
    run_aggregation(model, cfg)
    print_summary(model, cfg)
    out = capsys.readouterr().out
    assert "CC > 10" in out and "CC > 15" not in out


# Important 5: scope.exclude names directories too

def test_exclude_tests_directory(tmp_path):
    from codelens.parser.pydiscover import discover_python
    _write(tmp_path, {"tests/test_a.py": "x = 1\n", "pkg/a.py": "y = 1\n", "pkg/tests/test_b.py": "z = 1\n"})
    cfg = config_for(tmp_path, "scope:\n  exclude: [tests]\n")
    assert [Path(tu.path).relative_to(tmp_path).as_posix() for tu in discover_python(cfg)] == ["pkg/a.py"]


# Important 6: Halstead is linear in file size

def test_large_file_walks_quickly(tmp_path):
    from codelens.parser.py_walker import walk_python_file
    body = "".join(f"def f{i}(a, b):\n    x = a + b * {i}\n    if x > 3:\n        return x - 1\n"
                   f"    return [y for y in range(x) if y % 2]\n\n\n" for i in range(800))
    path = tmp_path / "big.py"
    path.write_text(body, encoding="utf-8")
    start = time.perf_counter()
    result = walk_python_file(path)
    assert len(result.functions) == 800
    assert time.perf_counter() - start < 3.0


# Important 7: an existing C project with a stray .py file is unchanged

def test_c_build_input_defaults_to_c_only(tmp_path):
    from codelens.parser.pydiscover import detect_languages
    _write(tmp_path, {"build/compile_commands.json": "[]", "tools/gen.py": "def g():\n    return 1\n"})
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text("project:\n  compile_commands: build/compile_commands.json\n  proj_dir: .\n",
                        encoding="utf-8")
    assert detect_languages(load_config(cfg_path)) == ["c"]
    cfg_path.write_text("project:\n  compile_commands: build/compile_commands.json\n  proj_dir: .\n"
                        "  languages: [c, python]\n", encoding="utf-8")
    assert detect_languages(load_config(cfg_path)) == ["c", "python"]
    cfg_path.write_text("project:\n  compile_commands: build/compile_commands.json\n  python_dir: tools\n",
                        encoding="utf-8")
    assert detect_languages(load_config(cfg_path)) == ["c", "python"]


# Important 8: a function's loc leaves out its nested functions

def test_loc_excludes_nested_function_bodies(tmp_path):
    from codelens.parser.py_walker import walk_python_file
    inner = "".join(f"        v{i} = {i}\n" for i in range(8))
    path = tmp_path / "n.py"
    path.write_text(f"def outer():\n    def inner():\n{inner}        return 1\n    return inner\n", encoding="utf-8")
    fns = {f.name: f for f in walk_python_file(path).functions}
    assert fns["outer.<locals>.inner"].loc == 10
    assert fns["outer"].loc == 2


def test_breach_fingerprint_reads_the_whole_python_function(tmp_path):
    from codelens.identity import function_source
    from codelens.parser.py_walker import walk_python_file
    path = tmp_path / "n.py"
    path.write_text("def outer():\n    def inner():\n        return 1\n    return inner()  # last line\n",
                    encoding="utf-8")
    outer = next(f for f in walk_python_file(path).functions if f.name == "outer")
    assert function_source(outer, {}).endswith("# last line")
