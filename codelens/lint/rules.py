"""ruff and pylint messages as CodeLens rules: severity, category, CWE and duplicates.

Each tool code becomes a rule in a built-in standard named after the tool, keyed
``ruff:<code>`` or ``pylint:<message id>``, so baselines, deviations, the PR check and SARIF treat
it like any other rule finding.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from codelens.standards.rules import Rule, Standard

# The category is the severity, as for codelens-hides: SARIF, GitLab and Code Climate outputs
# already map high/medium/low to error/warning/note and High/Medium/Low.
CATEGORIES = ["high", "medium", "low"]
_SARIF_LEVEL = {"high": "error", "medium": "warning", "low": "note"}
_PYLINT_SEVERITY = {"fatal": "high", "error": "high", "warning": "medium",
                    "refactor": "low", "convention": "low"}          # info: dropped

# ruff (flake8-bandit) security codes and the weakness each one reports
_RUFF_CWE = {
    "S101": "CWE-703", "S102": "CWE-95", "S103": "CWE-732", "S104": "CWE-605",
    "S105": "CWE-259", "S106": "CWE-259", "S107": "CWE-259", "S108": "CWE-377",
    "S110": "CWE-703", "S112": "CWE-703", "S113": "CWE-400",
    "S301": "CWE-502", "S302": "CWE-502", "S303": "CWE-327", "S304": "CWE-327",
    "S305": "CWE-327", "S307": "CWE-95", "S311": "CWE-330", "S320": "CWE-611",
    "S324": "CWE-327", "S501": "CWE-295", "S506": "CWE-502",
    "S602": "CWE-78", "S603": "CWE-78", "S604": "CWE-78", "S605": "CWE-78",
    "S606": "CWE-78", "S607": "CWE-78", "S608": "CWE-89", "S701": "CWE-79",
}

# ruff code -> pylint message id for checks that report the same thing at the same place
DUPLICATES = {
    "F401": "W0611",    # unused import
    "F841": "W0612",    # unused variable
    "B006": "W0102",    # mutable default argument
    "E999": "E0001",    # syntax error
    "F821": "E0602",    # undefined name
    "S307": "W0123",    # eval
    "S102": "W0122",    # exec
    "F811": "E0102",    # redefinition
    "B018": "W0104",    # statement with no effect
    "F632": "R0123",    # comparison with a literal using is
    "E722": "W0702",    # bare except
    "F601": "W0109",    # duplicate dict key
    "F706": "E0104",    # return outside function
    "F704": "E0105",    # yield outside function
    "B012": "W0150",    # return/break in finally
    # checks the Python standards turn on in both tools
    "E501": "C0301",    # line too long
    "W291": "C0303",    # trailing whitespace
    "W293": "C0303",    # whitespace on a blank line
    "W292": "C0304",    # no final newline
    "E401": "C0410",    # several imports on one line
    "E402": "C0413",    # import not at the top
    "E701": "C0321",    # several statements on one line (colon)
    "E702": "C0321",    # several statements on one line (semicolon)
    "E703": "W0301",    # trailing semicolon
    "E711": "C0121",    # comparison to None
    "E712": "C0121",    # comparison to True or False
    "E721": "C0123",    # type comparison
    "E731": "C3001",    # lambda assigned to a name
    "W605": "W1401",    # invalid escape sequence
    "B904": "W0707",    # raise without from inside except
    "BLE001": "W0718",  # broad exception caught
    "D100": "C0114",    # missing module docstring
    "D101": "C0115",    # missing class docstring
    "D102": "C0116",    # missing method docstring
    "D103": "C0116",    # missing function docstring
    "D419": "C0112",    # empty docstring
    "PLW0603": "W0603", # global statement
    "SIM118": "C0201",  # iterating dict.keys()
    "G004": "W1203",    # f-string in a logging call
}
_PAIR: dict[str, set[str]] = {}
for _ruff, _pylint in DUPLICATES.items():
    _PAIR.setdefault(_ruff, set()).add(_pylint)
    _PAIR.setdefault(_pylint, set()).add(_ruff)


@dataclass(frozen=True)
class LintFinding:
    tool: str           # "ruff" | "pylint"
    code: str           # ruff code (B006) or pylint message id (W0612)
    name: str           # ruff rule name or pylint symbol
    message: str
    file: Path
    line: int
    kind: str           # pylint message type (error, warning, ...); "" for ruff


def severity_of(f: LintFinding) -> str | None:
    """high, medium or low; None for a message that is dropped (pylint info)."""
    if f.tool == "pylint":
        return _PYLINT_SEVERITY.get(f.kind)
    family = _family(f.code)
    if family in ("F", "S") or (family == "E" and f.code.startswith("E9")):
        return "high"
    if family == "B":
        return "medium"
    return "low"


def _family(code: str) -> str:
    """ruff's rule family: the letters before the number (SIM108 -> SIM, F401 -> F)."""
    m = re.match(r"[A-Z]+", code)
    return m.group(0) if m else ""


RUFF_CODE = re.compile(r"^[A-Z]+[0-9]+$")
PYLINT_CODE = re.compile(r"^[CRWEFI][0-9]{4}$")
_PYLINT_KIND = {"C": "convention", "R": "refactor", "W": "warning", "E": "error", "F": "fatal", "I": "info"}


class _ToolRules(dict):
    """A lint standard's rules: the codes found this run, plus a rule made on demand for any
    well-formed code, so a deviation or triage entry for a code with no finding today still loads."""

    def __init__(self, tool: str, rules: dict):
        super().__init__(rules)
        self.tool = tool

    def _valid(self, code) -> bool:
        return isinstance(code, str) and bool((RUFF_CODE if self.tool == "ruff" else PYLINT_CODE).match(code))

    def __contains__(self, code) -> bool:
        return super().__contains__(code) or self._valid(code)

    def __missing__(self, code):
        if not self._valid(code):
            raise KeyError(code)
        kind = _PYLINT_KIND.get(code[0], "") if self.tool == "pylint" else ""
        rule = rule_for(LintFinding(self.tool, code, code, "", Path(), 0, kind))
        self[code] = rule
        return rule

    def get(self, code, default=None):
        return self[code] if code in self else default


def cwe_of(f: LintFinding) -> list[str]:
    cwe = _RUFF_CWE.get(f.code) if f.tool == "ruff" else None
    return [cwe] if cwe else []


def rule_for(f: LintFinding) -> Rule:
    severity = severity_of(f) or "low"
    return Rule(standard=f.tool, id=f.code, kind="rule", language="python", title=f.name or f.code,
                category=severity, decidable=True, scope="single-tu", check_type="import",
                cwe=cwe_of(f), severity=_SARIF_LEVEL[severity])


def lint_standard(tool: str, rules: list[Rule], version: str | None = None) -> Standard:
    std = Standard(id=tool, name=tool, revision=version or "", categories=list(CATEGORIES), language="python")
    std.rules = _ToolRules(tool, {r.id: r for r in rules})
    return std


def deduplicate(findings: list[LintFinding], prefer: str) -> list[LintFinding]:
    """Drop the non-preferred copy of a finding both tools report at the same file and line."""
    preferred = {(f.file, f.line, f.code) for f in findings if f.tool == prefer}   # files are resolved
    return [f for f in findings
            if f.tool == prefer or not any((f.file, f.line, c) in preferred for c in _PAIR.get(f.code, ()))]
