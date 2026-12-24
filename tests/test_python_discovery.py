"""Python file discovery and language detection (#141)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from codelens.config import load_config
from codelens.parser.pipeline import read_project
from codelens.parser.pydiscover import detect_languages, discover_python

FIXTURES = Path(__file__).parent / "fixtures"


def make_config(root: Path, extra: str = "", source_dir: str = ".") -> object:
    cfg = root / "config.yaml"
    cfg.write_text(f"project:\n  source_dir: {source_dir}\n{extra}", encoding="utf-8")
    return load_config(cfg)


def touch(root: Path, *names: str) -> None:
    for name in names:
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x = 1\n", encoding="utf-8")


def found(cfg) -> set[str]:
    root = cfg.project.source_dir
    return {tu.path.relative_to(root).as_posix() for tu in discover_python(cfg)}


def test_finds_package_modules_with_dotted_names(tmp_path):
    shutil.copytree(FIXTURES / "python_pkg", tmp_path / "pkg")
    cfg = make_config(tmp_path / "pkg")
    names = {tu.module_name for tu in discover_python(cfg)}
    assert {"shapes", "shapes.geometry", "shapes.io", "shapes.io.reader"} <= names
    assert all(tu.language == "python" and tu.defines == [] and tu.include_paths == []
               for tu in discover_python(cfg))


def test_module_names_without_pyproject_follow_the_path(tmp_path):
    touch(tmp_path, "app/__init__.py", "app/core.py", "script.py")
    names = {tu.module_name for tu in discover_python(make_config(tmp_path))}
    assert names == {"app", "app.core", "script"}


def test_skips_virtualenvs_build_and_caches(tmp_path):
    touch(tmp_path, "keep.py", ".venv/lib/site-packages/x.py", "venv/y.py", "env/z.py", ".tox/t.py",
          ".nox/n.py", "build/b.py", "dist/d.py", "__pycache__/c.py", "pkg.egg-info/w.py",
          "node_modules/m.py", ".git/g.py", "lib/site-packages/s.py", "stub.pyi")
    assert found(make_config(tmp_path)) == {"keep.py"}


def test_excluded_dirs_are_not_walked(tmp_path, monkeypatch):
    touch(tmp_path, "keep.py", *(f".venv/lib/site-packages/p{i}/m.py" for i in range(20)))
    listed: list[str] = []
    real_scandir = os.scandir

    def counting_scandir(path="."):
        listed.append(Path(path).as_posix())
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", counting_scandir)
    assert found(make_config(tmp_path)) == {"keep.py"}
    assert not [p for p in listed if "/.venv" in p]


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_gitignored_paths_are_skipped_in_a_git_repo(tmp_path):
    touch(tmp_path, "keep.py", "generated/g.py", "out.py")
    (tmp_path / ".gitignore").write_text("generated/\nout.py\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    assert found(make_config(tmp_path)) == {"keep.py"}


def test_no_git_repo_or_no_git_binary_is_fine(tmp_path, monkeypatch, capsys):
    touch(tmp_path, "keep.py")
    (tmp_path / ".gitignore").write_text("keep.py\n", encoding="utf-8")
    monkeypatch.setenv("PATH", "")
    assert found(make_config(tmp_path)) == {"keep.py"}
    assert capsys.readouterr().out == ""


def test_scope_exclude_globs_apply(tmp_path):
    touch(tmp_path, "keep.py", "gen/a_pb2.py", "tests/test_x.py")
    cfg = make_config(tmp_path, "scope:\n  exclude: ['gen/*', '*_pb2.py']\n")
    assert found(cfg) == {"keep.py", "tests/test_x.py"}


def test_python_dir_limits_the_scan(tmp_path):
    touch(tmp_path, "top.py", "tools/gen.py")
    cfg = make_config(tmp_path, "  python_dir: tools\n")
    assert {tu.module_name for tu in discover_python(cfg)} == {"gen"}


def test_detect_languages(tmp_path):
    touch(tmp_path / "py", "a.py")
    touch(tmp_path / "c", "a.c")
    touch(tmp_path / "both", "a.c", "b.py")
    assert detect_languages(make_config(tmp_path / "py")) == ["python"]
    assert detect_languages(make_config(tmp_path / "c")) == ["c"]
    assert detect_languages(make_config(tmp_path / "both")) == ["c", "python"]
    cc = tmp_path / "cc"
    touch(cc, "compile_commands.json")
    cfg = load_config(_write(cc / "config.yaml", "project:\n  compile_commands: compile_commands.json\n"))
    assert "c" in detect_languages(cfg)


def test_configured_languages_win_over_detection(tmp_path):
    touch(tmp_path, "a.c", "b.py")
    assert detect_languages(make_config(tmp_path, "  languages: [python]\n")) == ["python"]


def test_mixed_repo_reads_c_and_python(tmp_path):
    shutil.copytree(FIXTURES / "mixed_c_python", tmp_path / "m")
    result = read_project(make_config(tmp_path / "m"))
    by_lang = {tu.path.name: tu.language for tu in result.source_files}
    assert by_lang == {"drv.c": "c", "gen.py": "python"}


def test_python_only_directory_mode_reads_no_c(tmp_path):
    touch(tmp_path, "a.c", "b.py")
    result = read_project(make_config(tmp_path, "  languages: [python]\n"))
    assert [tu.path.name for tu in result.source_files] == ["b.py"]


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_a_project_inside_a_folder_named_build_is_still_scanned(tmp_path):
    root = tmp_path / "build" / "proj"
    touch(root, "keep.py")
    assert found(make_config(root)) == {"keep.py"}
