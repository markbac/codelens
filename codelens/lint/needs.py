"""What the selected Python standards need from the ruff and pylint runs (#139 PR 3).

A standard's tool_map names the tool codes behind each guideline. When a guideline is selected,
its codes are added to the run (ruff --extend-select, pylint --enable), so they are checked even
when the project's own config leaves them out or ignores them: the standard wins. Codes the
installed tool does not know are left out with one warning line per tool.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Settings a standard implies. Line length applies only with CodeLens's own default rules; with the
# project's config its own line length is kept. The docstring convention always applies.
STANDARD_SETTINGS: dict[str, dict[str, Any]] = {
    "pep8": {"line_length": 79, "line_rule": "line-length"},
    "google-python": {"line_length": 80, "line_rule": "line-length", "convention": "google"},
    "pep257": {"convention": "pep257"},
}


@dataclass(frozen=True)
class LintNeeds:
    ruff: tuple[str, ...] = ()            # codes or prefixes (N8), for --extend-select
    pylint: tuple[str, ...] = ()          # message ids, for --enable
    line_length: int | None = None
    convention: str | None = None         # pydocstyle convention: pep257 or google
    unknown: tuple[str, ...] = ()         # one warning line per tool: "ruff does not know ..."


def _known(pattern: str, known: set[str] | None) -> bool:
    """An exact code the tool has, or a prefix pattern (N8*) that covers at least one."""
    if known is None:                     # tool missing: nothing will run, keep the code
        return True
    if pattern.endswith("*"):
        return any(c.startswith(pattern[:-1]) for c in known)
    return pattern in known


def lint_needs(standards: dict, rules: list, cache_dir=None) -> LintNeeds:
    """The codes and settings the selected rules of Python standards need, in selection order."""
    from codelens.lint.catalogue import known_codes
    from codelens.standards.rules import RuleFileError

    selected: dict[str, set[str]] = {}
    for rule in rules:
        std = standards.get(rule.standard)
        if std is not None and std.language == "python" and std.tool_map:
            selected.setdefault(rule.standard, set()).add(rule.id)
    conventions = {sid: STANDARD_SETTINGS[sid]["convention"] for sid in selected
                   if "convention" in STANDARD_SETTINGS.get(sid, {})}
    if len(set(conventions.values())) > 1:
        raise RuleFileError("standards.enabled: " + " and ".join(sorted(conventions))
                            + " need different docstring conventions; enable only one of them")
    from codelens.lint import tools
    listing_failed = {"ruff": False, "pylint": False}
    problems_extra: list[str] = []
    codes: dict[str, list[str]] = {"ruff": [], "pylint": []}
    unknown: dict[str, list[str]] = {"ruff": [], "pylint": []}
    line_length = None
    for sid, ids in selected.items():
        settings = STANDARD_SETTINGS.get(sid, {})
        if line_length is None and settings.get("line_rule") in ids:
            line_length = settings["line_length"]
        for tool in ("ruff", "pylint"):
            known = known_codes(tool, cache_dir)
            if known is None and tools.available(tool):
                # the codes cannot be checked: sending one the tool lacks would fail the whole run
                if not listing_failed[tool]:
                    listing_failed[tool] = True
                    problems_extra.append(f"could not list {tool}'s rule codes; the Python standards' "
                                          f"{tool} codes are left out of the run")
                continue
            for code, rid in standards[sid].tool_map.get(tool, {}).items():
                if rid not in ids:
                    continue
                if not _known(code, known):
                    entry = f"{code.rstrip('*')} ({sid})"
                    if entry not in unknown[tool]:
                        unknown[tool].append(entry)
                elif code.rstrip("*") not in codes[tool]:
                    codes[tool].append(code.rstrip("*"))
    problems = tuple(f"{tool} does not know {', '.join(items)}; left out of the run"
                     for tool, items in unknown.items() if items) + tuple(problems_extra)
    return LintNeeds(tuple(codes["ruff"]), tuple(codes["pylint"]), line_length,
                     next(iter(conventions.values()), None), problems)
