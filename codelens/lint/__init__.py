"""ruff and pylint findings on the Python files CodeLens analyses (#139 PR 2).

`run_linters` runs each enabled tool once per analysis (memoised on the model, cached on disk by
file contents) and keeps only findings in analysed Python files. The findings become rule
breaches: directly when coding standards are off, through `run_standards` (so deviations and
triage apply) when they are on.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from codelens.lint.needs import LintNeeds, lint_needs
from codelens.lint.rules import LintFinding, deduplicate, lint_standard, rule_for, severity_of

__all__ = ["LintNeeds", "LintResult", "lint_breaches", "lint_needs", "lint_rules", "lint_standards", "run_linters"]

_CACHE_SCHEMA = 2


@dataclass
class LintResult:
    findings: list[LintFinding] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    versions: dict[str, str | None] = field(default_factory=dict)
    files: dict[str, Path] = field(default_factory=dict)     # normalised path -> the model's path
    ran: set[str] = field(default_factory=set)               # tools that ran (or were cached) cleanly


def _norm(path) -> str:
    """A path as the tools and the model can both be matched by: links resolved, case folded on Windows."""
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(os.path.abspath(str(path)))


def _python_files(model, config) -> dict[str, Path]:
    from codelens.standards.sourcechecks import analysed_modules
    return {_norm(m.path): Path(m.path) for m in analysed_modules(model, config, language="python")}


def _tool_version(tool: str) -> str | None:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version(tool)
    except PackageNotFoundError:
        return None


def lint_root(tool: str, config) -> Path:
    """Where `tool` runs: the nearest folder from the Python root up to the repository root that has
    the project's own config for it, else the repository root."""
    from codelens.identity import project_root
    from codelens.lint.tools import project_config
    from codelens.parser.pydiscover import python_root
    top = project_root(config).resolve()
    here = Path(python_root(config)).resolve()
    while True:
        if project_config(tool, here) is not None:
            return here
        if here == top or here.parent == here or top not in here.parents:
            return top
        here = here.parent


def _cache_key(config, roots: dict[str, Path], files: dict[str, Path], tools: list[str],
               needs: LintNeeds | None = None) -> str:
    from codelens.lint import tools as lint_tools
    from codelens.lint.tools import project_config
    h = hashlib.sha256()
    meta = {"schema": _CACHE_SCHEMA, "python": dataclasses.asdict(config.python),
            "versions": {t: _tool_version(t) for t in tools},
            "needs": dataclasses.asdict(needs) if needs else None,
            "defaults": [lint_tools.CODELENS_RUFF_RULES, lint_tools.CODELENS_PYLINT_DISABLE,
                         lint_tools.CODELENS_RUFF_CONFIG]}
    h.update(json.dumps(meta, sort_keys=True, default=str).encode())
    for tool in tools:
        cfg_file = project_config(tool, roots[tool])
        h.update(f"\0{tool}:{cfg_file}\0".encode())
        if cfg_file is not None:
            h.update(cfg_file.read_bytes())
    for key in sorted(files):
        h.update(f"\0{key}\0".encode())
        try:
            h.update(hashlib.sha256(files[key].read_bytes()).digest())
        except OSError:
            h.update(b"missing")
    return h.hexdigest()


def _read_cache(path: Path) -> list[LintFinding] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [LintFinding(d["tool"], d["code"], d["name"], d["message"], Path(d["file"]), d["line"], d["kind"])
                for d in data["findings"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write_cache(path: Path, findings: list[LintFinding]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{**dataclasses.asdict(f), "file": str(f.file)} for f in findings]
        path.write_text(json.dumps({"findings": rows}), encoding="utf-8")
    except OSError:
        pass                                  # a cache that cannot be written only costs time


def _report(problems: list[str]) -> None:
    from rich.console import Console
    from rich.markup import escape
    console = Console(stderr=True, soft_wrap=True)
    for problem in problems:
        console.print(f"[yellow][codelens][/yellow] {escape(problem)}", markup=True, highlight=False)


def run_linters(model, config, needs: LintNeeds | None = None) -> LintResult:
    """ruff and pylint findings in the analysed Python files, once per model and set of needs."""
    if needs == LintNeeds():
        needs = None
    memo = model.__dict__.setdefault("_lint_results", {})
    if needs in memo:
        return memo[needs]
    result = LintResult()
    files = _python_files(model, config)
    py = config.python
    enabled = [t for t, c in (("ruff", py.ruff), ("pylint", py.pylint)) if c.enabled]
    if files and enabled:
        result.problems.extend(needs.unknown if needs else ())
        _lint(result, config, files, enabled, needs)
    memo[needs] = result
    model._lint_result = result               # the latest run, for outputs without standards
    _report(result.problems)
    return result


def _lint(result: LintResult, config, files: dict[str, Path], enabled: list[str],
          needs: LintNeeds | None = None) -> None:
    from codelens.lint import tools

    result.files = files
    roots = {tool: lint_root(tool, config) for tool in enabled}
    use_cache = bool(getattr(config.tool, "parse_cache", True))
    cache_file = None
    found: list[LintFinding] | None = None
    if use_cache:
        cache_file = Path(config.output.cache_dir) / "lint" / f"{_cache_key(config, roots, files, enabled, needs)}.json"
        found = _read_cache(cache_file)
    if found is not None:
        # a tool that is not installed has no findings in the cache; say so again, as a fresh run would
        result.problems.extend(tools.not_installed(t) for t in enabled if not tools.available(t))
        result.ran.update(t for t in enabled if tools.available(t))
    else:
        paths = sorted(files.values(), key=str)
        runners = {"ruff": lambda: tools.run_ruff(paths, roots["ruff"], config.python.ruff, needs),
                   "pylint": lambda: tools.run_pylint(paths, roots["pylint"], config.python.pylint, needs)}
        with ThreadPoolExecutor(max_workers=len(enabled)) as pool:
            runs = list(pool.map(lambda t: runners[t](), enabled))
        found = []
        failed = False
        for run in runs:
            result.versions[run.tool] = run.version
            if run.problem:
                result.problems.append(run.problem)
                failed = failed or run.installed      # not installed is a stable state; a failure is not
            else:
                result.ran.add(run.tool)
            found.extend(run.findings)
        if cache_file is not None and not failed:
            _write_cache(cache_file, found)
    kept = [f for f in found if _norm(f.file) in files and severity_of(f) is not None]
    result.findings = deduplicate(kept, config.python.prefer)


def lint_rules(result: LintResult) -> list:
    """One rule per tool code found, in first-seen order."""
    rules: dict[str, object] = {}
    for f in result.findings:
        rule = rule_for(f)
        rules.setdefault(rule.key, rule)
    return list(rules.values())


def lint_standards(result: LintResult) -> dict:
    """The built-in ruff and pylint standards, holding the rules of the findings this run."""
    by_tool: dict[str, list] = {"ruff": [], "pylint": []}    # both always, so deviations of either load
    for rule in lint_rules(result):
        by_tool.setdefault(rule.standard, []).append(rule)
    return {tool: lint_standard(tool, rules, result.versions.get(tool) or _tool_version(tool))
            for tool, rules in by_tool.items()}


def lint_breaches(model, config, result: LintResult | None = None) -> list:
    """One rule Breach per finding (ids are assigned by compute_breaches)."""
    from codelens.identity import project_root
    from codelens.standards import _enclosing_function, _finding

    result = result if result is not None else run_linters(model, config)
    root = project_root(config)
    texts: dict[Path, list[str]] = {}
    out = []
    for f in result.findings:
        file = result.files[_norm(f.file)]
        if file not in texts:
            try:
                texts[file] = file.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                texts[file] = []
        lines = texts[file]
        text = lines[f.line - 1] if 0 < f.line <= len(lines) else ""
        breach = _finding(rule_for(f), root, file, f.line, _enclosing_function(model, file, f.line), text)
        breach.description = f"{f.message} ({f.name})" if f.name else f.message
        out.append(breach)
    return out
