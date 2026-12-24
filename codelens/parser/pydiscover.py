"""Find the Python files of a project and work out which languages it contains (#141).

Excluded directories are pruned while walking, so a virtual environment with thousands of
site-packages files costs one directory listing, not a scan of every file in it.
"""

from __future__ import annotations

import fnmatch
import os
import subprocess
from pathlib import Path

from codelens.config import CodeLensConfig
from codelens.parser.dirscan import _classify_boundary
from codelens.parser.ewp import C_SUFFIXES, TranslationUnit

_SKIP_DIRS = {
    ".venv", "venv", "env", ".tox", ".nox", "build", "dist", "__pycache__", "site-packages",
    "node_modules", ".git", ".mypy_cache", ".pytest_cache", ".ruff_cache",
}


def _skip_dir(name: str) -> bool:
    return name in _SKIP_DIRS or name.endswith(".egg-info")


def python_root(config: CodeLensConfig) -> Path:
    """The directory scanned for Python files."""
    project = config.project
    return Path(project.python_dir or project.source_dir or project.proj_dir)


def _git_ignored(root: Path) -> tuple[set[str], set[str]]:
    """Files and directories (relative to root, posix) that git ignores; empty when git or a
    repository is not available."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"],
            cwd=root, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return set(), set()
    if out.returncode != 0:
        return set(), set()
    files, dirs = set(), set()
    for entry in out.stdout.decode("utf-8", "replace").split("\0"):
        if entry.endswith("/"):
            dirs.add(entry.rstrip("/"))
        elif entry:
            files.add(entry)
    return files, dirs


def _matches(rel: str, name: str, patterns: list[str]) -> bool:
    """scope.exclude globs, matched against the path relative to the scanned root or the file name."""
    return any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) for p in patterns)


def _walk(root: Path, suffix: str | tuple[str, ...], patterns: list[str], ignored: tuple[set[str], set[str]]):
    ignored_files, ignored_dirs = ignored
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        rel_dir = here.relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        dirnames[:] = sorted(
            d for d in dirnames
            if not _skip_dir(d) and (f"{rel_dir}/{d}" if rel_dir else d) not in ignored_dirs
            and not _matches(f"{rel_dir}/{d}" if rel_dir else d, d, patterns))    # exclude: [tests]
        for name in sorted(filenames):
            if not name.endswith(suffix):
                continue
            path = here / name
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if rel in ignored_files or _matches(rel, name, patterns):
                continue
            yield path


def _source_roots(root: Path) -> list[Path]:
    """Package roots named in pyproject.toml (setuptools find/package-dir), or src/ in a src layout."""
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return []
    try:
        try:
            import tomllib
        except ModuleNotFoundError:   # Python 3.10
            import tomli as tomllib   # type: ignore[no-redef]
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except Exception:
        return []
    setuptools = data.get("tool", {}).get("setuptools", {})
    roots: list[str] = []
    find = (setuptools.get("packages") or {}).get("find") if isinstance(setuptools.get("packages"), dict) else None
    if isinstance(find, dict):
        roots += [str(w) for w in find.get("where", [])]
    package_dir = setuptools.get("package-dir")
    if isinstance(package_dir, dict) and package_dir.get(""):
        roots.append(str(package_dir[""]))
    if not roots and (root / "src").is_dir():
        roots.append("src")
    return sorted({(root / r).resolve() for r in roots}, key=lambda p: len(p.parts), reverse=True)


def module_name(path: Path, root: Path, source_roots: list[Path]) -> str:
    """Dotted module name for a .py file: relative to the deepest source root holding it, else to root."""
    base = next((r for r in source_roots if path.resolve().is_relative_to(r)), root.resolve())
    parts = list(path.resolve().relative_to(base).with_suffix("").parts)
    if parts and parts[-1] == "__init__" and len(parts) > 1:
        parts = parts[:-1]
    return ".".join(parts)


def discover_python(config: CodeLensConfig) -> list[TranslationUnit]:
    """Translation units for the project's .py files (not .pyi), with dotted module names."""
    root = python_root(config)
    if not root.is_dir():
        return []
    patterns = list(getattr(config.scope, "exclude", []) or [])
    roots = _source_roots(root)
    return [
        TranslationUnit(path=path, defines=[], include_paths=[],
                        boundary_class=_classify_boundary(path, root, config), iar_group=None,
                        language="python", module_name=module_name(path, root, roots))
        for path in _walk(root, ".py", patterns, _git_ignored(root))
    ]


def _has_file(root: Path | None, suffix: str | tuple[str, ...], patterns: list[str]) -> bool:
    if root is None or not Path(root).is_dir():
        return False
    return next(_walk(Path(root), suffix, patterns, (set(), set())), None) is not None


def detect_languages(config: CodeLensConfig) -> list[str]:
    """project.languages when set. Otherwise a C build input (an .ewp, compile_commands, Keil or
    CubeIDE project) means C, plus Python only when project.python_dir names where it is, so a
    stray script in an existing C project changes nothing. In directory mode, C and C++ files mean C and
    .py files mean Python."""
    if config.project.languages:
        return list(config.project.languages)
    patterns = list(getattr(config.scope, "exclude", []) or [])
    if config.project.mode != "directory":
        langs = ["c"]
        if config.project.python_dir and _has_file(config.project.python_dir, ".py", patterns):
            langs.append("python")
        return langs
    langs = []
    if _has_file(config.project.source_dir, C_SUFFIXES, patterns):
        langs.append("c")
    if _has_file(python_root(config), ".py", patterns):
        langs.append("python")
    return langs
