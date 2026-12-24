"""Documentation coverage (Python docstrings, C Doxygen) and per-language thresholds."""

import json
import shutil
from pathlib import Path

import pytest

from codelens.baseline import compute_breaches, compute_breaches_from_json
from codelens.config import load_config
from codelens.metrics.aggregates import aggregate_module_metrics
from codelens.model.project import FunctionMetrics, ModuleMetrics, ProjectModel
from codelens.parser.pipeline import run_pipeline

FIXTURES = Path(__file__).parent / "fixtures"


def config_for(root: Path, extra: str = ""):
    cfg = root / "config.yaml"
    cfg.write_text(f"project:\n  source_dir: .\n{extra}output:\n  reports_dir: {root.as_posix()}/out/reports\n"
                   f"  exports_dir: {root.as_posix()}/out/exports\n  cache_dir: {root.as_posix()}/out/cache\n",
                   encoding="utf-8")
    return load_config(cfg)


def _needs_libclang():
    from codelens.libclang_locate import LibclangError, locate_libclang
    try:
        locate_libclang(None)
    except LibclangError:
        pytest.skip("needs libclang")


def _model(tmp_path, functions):
    from codelens.model.project import BoundaryClass
    by_file: dict = {}
    for f in functions:
        by_file.setdefault(f.file, []).append(f)
    model = ProjectModel(ewp_path=tmp_path, configuration="x")
    for path, fns in by_file.items():
        model.modules.append(ModuleMetrics(path=path, boundary_class=BoundaryClass.FIRST_PARTY, functions=fns,
                                           language=fns[0].language))
    return model


def test_python_functions_use_python_thresholds(tmp_path):
    cfg = config_for(tmp_path)
    py = FunctionMetrics(name="p", file=tmp_path / "a.py", line=1, cyclomatic_complexity=12, language="python")
    c = FunctionMetrics(name="c", file=tmp_path / "a.c", line=1, cyclomatic_complexity=12)
    breaches = compute_breaches(_model(tmp_path, [py, c]), cfg)
    assert [(b.function, b.threshold) for b in breaches if b.metric == "cyclomatic_complexity"] == [("p", 10)]


def test_main_sequence_distance_is_for_c_modules_only(tmp_path):
    cfg = config_for(tmp_path)
    model = _model(tmp_path, [FunctionMetrics(name="p", file=tmp_path / "a.py", line=1, language="python"),
                              FunctionMetrics(name="c", file=tmp_path / "a.c", line=1)])
    for m in model.modules:
        m.main_sequence_distance = 0.99
    breaches = compute_breaches(model, cfg)
    assert [b.file for b in breaches if b.metric == "main_sequence_distance"] == ["a.c"]


@pytest.fixture
def pkg_model(tmp_path):
    root = tmp_path / "pkg"
    shutil.copytree(FIXTURES / "python_pkg", root)

    def build(extra=""):
        cfg = config_for(root, "  languages: [python]\n" + extra)
        model = run_pipeline(cfg, jobs=1, use_cache=False)
        aggregate_module_metrics(model)
        return model, cfg
    return build


def test_doc_coverage_counts_public_functions_only(pkg_model):
    model, _cfg = pkg_model()
    geometry = next(m for m in model.modules if m.path.name == "geometry.py")
    assert (geometry.public_functions, geometry.documented_functions) == (4, 3)
    assert geometry.doc_coverage == pytest.approx(0.75)


def test_module_with_no_public_functions_is_fully_covered(tmp_path):
    model = _model(tmp_path, [FunctionMetrics(name="_p", file=tmp_path / "a.py", line=1, language="python",
                                              is_public=False)])
    aggregate_module_metrics(model)
    assert model.modules[0].doc_coverage == 1.0


def test_doc_coverage_breach_only_when_minimum_set(pkg_model):
    model, cfg = pkg_model()
    assert not [b for b in compute_breaches(model, cfg) if b.metric == "doc_coverage"]
    model, cfg = pkg_model("thresholds:\n  doc_coverage_min: 0.8\n".replace("thresholds", "thresholds", 1))
    hits = [b for b in compute_breaches(model, cfg) if b.metric == "doc_coverage"]
    geometry = [b for b in hits if b.file.endswith("geometry.py")]
    assert len(geometry) == 1 and geometry[0].kind == "module"
    assert geometry[0].value == pytest.approx(0.75) and geometry[0].threshold == 0.8


def test_doc_summary(pkg_model):
    from codelens.metrics.aggregates import compute_doc_summary
    model, _cfg = pkg_model()
    compute_doc_summary(model)
    py = model.doc_summary["by_language"]["python"]
    assert py["public"] == sum(m.public_functions for m in model.first_party_modules())
    assert 0 < py["coverage"] <= 1 and model.doc_summary["overall"] == pytest.approx(py["coverage"])
    assert py["modules"] >= py["modules_documented"] >= 1


def test_doc_summary_in_json_export(pkg_model):
    from codelens.metrics.aggregates import compute_doc_summary
    from codelens.output.exports import export_json
    model, cfg = pkg_model()
    compute_doc_summary(model)
    export_json(model, cfg)
    payload = json.loads((cfg.output.exports_dir / "codelens_results.json").read_text(encoding="utf-8"))
    assert payload["documentation"]["by_language"]["python"]["public"] > 0
    geometry = next(m for m in payload["modules"] if m["path"].endswith("geometry.py"))
    assert geometry["doc_coverage"] == pytest.approx(0.75)


def test_json_breaches_use_doc_coverage_and_python_thresholds(pkg_model):
    from codelens.metrics.aggregates import compute_doc_summary
    from codelens.output.exports import export_json
    model, cfg = pkg_model("thresholds:\n  doc_coverage_min: 0.8\n")
    compute_doc_summary(model)
    export_json(model, cfg)
    # rule findings (ruff, pylint, coding standards) are not rebuilt from the JSON export
    live = sorted((b.id, b.value) for b in compute_breaches(model, cfg) if b.kind != "rule")
    from_json = sorted((b.id, b.value) for b in compute_breaches_from_json(
        cfg.output.exports_dir / "codelens_results.json", cfg))
    assert from_json == live


@pytest.fixture
def doc_c(tmp_path):
    _needs_libclang()
    root = tmp_path / "docc"
    shutil.copytree(FIXTURES / "doc_c", root)
    model = run_pipeline(config_for(root, "tool:\n  target: native\n"), jobs=1, use_cache=False)
    aggregate_module_metrics(model)
    return model


def test_c_doxygen_comments_count_plain_comments_do_not(doc_c):
    fns = {f.name: f for f in doc_c.all_functions()}
    assert {n for n, f in fns.items() if f.documented} == {"block_doc", "line_doc", "bang_doc", "header_doc",
                                                            "hidden"}
    assert fns["hidden"].is_public is False
    assert all(f.is_public for n, f in fns.items() if n != "hidden")
    doc = next(m for m in doc_c.modules if m.path.name == "doc.c")
    assert (doc.public_functions, doc.documented_functions) == (6, 4)


def test_c_file_header_sets_module_documented(doc_c):
    by_name = {m.path.name: m for m in doc_c.modules}
    assert by_name["doc.c"].module_documented is True
    assert by_name["nohead.c"].module_documented is False


def test_doc_summary_lines_name_each_language():
    from codelens.output.console import doc_summary_lines
    summary = {"overall": 0.5, "by_language": {
        "c": {"public": 4, "documented": 1, "coverage": 0.25, "modules_documented": 1, "modules": 2},
        "python": {"public": 4, "documented": 3, "coverage": 0.75, "modules_documented": 2, "modules": 2}}}
    assert doc_summary_lines(summary) == [
        "C: 1 of 4 public functions documented (25%), 1 of 2 files with a file comment",
        "Python: 3 of 4 public functions documented (75%), 2 of 2 modules with a docstring",
    ]
    assert doc_summary_lines({}) == []


def test_run_aggregation_fills_doc_summary(pkg_model):
    from codelens.metrics.aggregates import run_aggregation
    model, cfg = pkg_model()
    run_aggregation(model, cfg)
    assert model.doc_summary["by_language"]["python"]["public"] > 0
