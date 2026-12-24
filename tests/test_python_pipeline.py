"""Python files in the parse pipeline (#141, #142, #146): no libclang, parse errors, mixed repos."""

import shutil
import subprocess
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


def no_libclang(monkeypatch):
    import codelens.libclang_locate as locate
    import codelens.parser.ast_walker as walker

    def refuse(*_a, **_k):
        raise AssertionError("libclang must not be used for a Python-only run")

    monkeypatch.setattr(locate, "locate_libclang", refuse)
    monkeypatch.setattr(walker, "_ensure_clang", refuse)


@pytest.fixture
def pkg(tmp_path):
    shutil.copytree(FIXTURES / "python_pkg", tmp_path / "pkg")
    return tmp_path / "pkg"


def test_python_only_run_needs_no_libclang(pkg, monkeypatch, capsys):
    no_libclang(monkeypatch)
    model = run_pipeline(config_for(pkg, "  languages: [python]\n"), jobs=1, use_cache=False)
    out = capsys.readouterr().out.lower()
    assert "libclang" not in out and "compiler" not in out
    names = {f.name for f in model.all_functions()}
    assert {"area", "classify", "Shape.__init__", "parse", "Reader.Inner.read_all"} <= names
    assert all(m.language == "python" for m in model.modules)


def test_detected_python_only_run_needs_no_libclang(pkg, monkeypatch):
    no_libclang(monkeypatch)
    model = run_pipeline(config_for(pkg), jobs=1, use_cache=False)
    assert model.all_functions()


def test_syntax_error_file_is_one_parse_error(pkg):
    model = run_pipeline(config_for(pkg, "  languages: [python]\n"), jobs=1, use_cache=False)
    assert model.parse_stats["failed"] == 1
    assert model.parse_stats["parsed_ok"] == model.parse_stats["in_scope"] - 1
    assert any(f.name == "area" for f in model.all_functions())


def test_non_utf8_python_file_is_a_parse_error(tmp_path):
    (tmp_path / "ok.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (tmp_path / "latin.py").write_bytes(b"def g():\n    return '\xe9'\n")
    model = run_pipeline(config_for(tmp_path, "  languages: [python]\n"), jobs=1, use_cache=False)
    assert model.parse_stats["failed"] == 1 and [f.name for f in model.all_functions()] == ["f"]


def test_module_documented_and_imports_resolve_to_project_files(pkg):
    model = run_pipeline(config_for(pkg, "  languages: [python]\n"), jobs=1, use_cache=False)
    by_name = {m.path.name: m for m in model.modules if m.path.parent.name in ("shapes", "io")}
    reader = by_name["reader.py"]
    assert reader.module_documented is True
    assert [p.name for p in reader.includes] == ["geometry.py"]


def test_python_results_are_cached(pkg):
    cfg = config_for(pkg, "  languages: [python]\n")
    first = run_pipeline(cfg, jobs=1, use_cache=True)
    second = run_pipeline(cfg, jobs=1, use_cache=True)
    key = lambda m: sorted((f.name, f.cyclomatic_complexity) for f in m.all_functions())  # noqa: E731
    assert key(first) == key(second)
    assert any((pkg / "out" / "cache" / "parse").iterdir())


@pytest.fixture
def mixed(tmp_path):
    shutil.copytree(FIXTURES / "mixed_c_python", tmp_path / "m")
    return tmp_path / "m"


def _needs_libclang():
    from codelens.libclang_locate import LibclangError, locate_libclang
    try:
        locate_libclang(None)
    except LibclangError:
        pytest.skip("needs libclang")


def test_mixed_repo_has_both_languages_and_c_is_unchanged(mixed, tmp_path):
    _needs_libclang()
    both = run_pipeline(config_for(mixed, "tool:\n  target: native\n"), jobs=1, use_cache=False)
    c_only_root = tmp_path / "c_only"
    shutil.copytree(mixed / "src", c_only_root / "src")
    c_only = run_pipeline(config_for(c_only_root, "tool:\n  target: native\n"), jobs=1, use_cache=False)
    c_fns = lambda m: sorted((f.name, f.cyclomatic_complexity, f.cognitive_complexity, f.loc,  # noqa: E731
                              f.halstead_volume) for f in m.all_functions() if f.language == "c")
    assert c_fns(both) == c_fns(c_only)
    assert [f.name for f in both.all_functions() if f.language == "python"] == ["init", "main"]


def test_same_function_name_in_c_and_python_is_not_merged(mixed):
    _needs_libclang()
    from codelens.graph.engines import run_graph_engine
    cfg = config_for(mixed, "tool:\n  target: native\n")
    model = run_pipeline(cfg, jobs=1, use_cache=False)
    run_graph_engine(model, cfg)
    by_lang = {(f.name, f.language): f for f in model.all_functions()}
    assert by_lang[("helper", "c")].fan_in == 1          # called by the C init only
    assert by_lang[("init", "python")].fan_in == 1       # called by gen.main
    assert by_lang[("init", "c")].fan_in == 0            # not by the Python main


def test_python_method_calls_resolve_within_the_module(tmp_path):
    from codelens.graph.engines import build_call_graph
    (tmp_path / "k.py").write_text(
        "class K:\n    def a(self):\n        return self._b()\n\n    def _b(self):\n        return 1\n",
        encoding="utf-8")
    model = run_pipeline(config_for(tmp_path, "  languages: [python]\n"), jobs=1, use_cache=False)
    graph = build_call_graph(model)
    k = (tmp_path / "k.py").as_posix()
    assert graph.has_edge(f"py:{k}:K.a", f"py:{k}:K._b")


def test_python_file_line_counts(pkg):
    from codelens.metrics.file_metrics import compute_file_metrics
    model = run_pipeline(config_for(pkg, "  languages: [python]\n"), jobs=1, use_cache=False)
    compute_file_metrics(model)
    geometry = next(m for m in model.modules if m.path.name == "geometry.py")
    text = geometry.path.read_text(encoding="utf-8").splitlines()
    docstrings = 5               # module, area, classify, Shape, __init__: one line each
    blank = sum(1 for line in text if not line.strip())
    assert geometry.file_total_lines == len(text)
    assert geometry.file_blank_lines == blank
    assert geometry.file_comment_lines == docstrings
    assert geometry.file_sloc == len(text) - blank - docstrings


def test_python_comment_lines_with_hash_comments():
    from codelens.metrics.file_metrics import _classify_lines
    counts = _classify_lines('"""Doc\nmore."""\n# note\nx = 1  # trailing\n\nurl = "http://x//y"\n',
                             language="python")
    assert (counts.comment_lines, counts.code_lines, counts.blank_lines) == (3, 2, 1)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_complexity_trend_classifies_old_python_versions(tmp_path):
    from codelens.complexity_trend import _complexity_proxy
    assert _complexity_proxy("# if for while\nx = 1\n", language="python") == 1   # comments ignored
    assert _complexity_proxy("if a and b:\n    pass\nelif c:\n    pass\n", language="python") == 4
    assert _complexity_proxy("if (a && b) {}\n") == 3                              # C unchanged
    subprocess.run(["git", "--version"], check=True, capture_output=True)


def test_python_dead_code_candidates_are_private_uncalled_functions(tmp_path):
    from codelens.graph.engines import run_graph_engine
    (tmp_path / "d.py").write_text(
        "def api():\n    return _used()\n\n\ndef _used():\n    return 1\n\n\ndef _unused():\n    return 2\n\n\n"
        "class K:\n    def __len__(self):\n        return 0\n", encoding="utf-8")
    cfg = config_for(tmp_path, "  languages: [python]\n")
    model = run_pipeline(cfg, jobs=1, use_cache=False)
    run_graph_engine(model, cfg)
    assert [f.name for f in model.dead_candidates] == ["_unused"]


def test_preflight_does_not_look_for_libclang_without_c(pkg, monkeypatch):
    from codelens.preflight import run_static_preflight
    no_libclang(monkeypatch)
    assert not [i for i in run_static_preflight(config_for(pkg, "  languages: [python]\n")) if i.level == "error"]
