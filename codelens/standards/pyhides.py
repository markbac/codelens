"""python-hides: suppression comments in Python that may hide a finding (#139 PR 3).

A ``# noqa``, ``# pylint: disable`` or ``# type: ignore`` makes a tool go quiet while the problem
may still be there. Comments are read with Python's tokenizer, so text inside strings and
docstrings is never taken for a suppression. Line-scoped suppressions with a deviation reference
(DEV-012, "deviation record") on the line or within 15 lines above are not reported, as in
codelens-hides; bare and file-wide suppressions always are.
"""

from __future__ import annotations

import io
import re
import tokenize

from codelens.standards.engines import source_check
from codelens.standards.hides import DEFAULT_DEVIATION, DEVIATION_LOOKBACK

_NOQA = re.compile(r"#\s*noqa\b(?P<codes>\s*:\s*[A-Z]+[0-9]+(?:[\s,]+[A-Z]+[0-9]+)*)?", re.IGNORECASE)
_FILE_NOQA = re.compile(r"#\s*(?:ruff|flake8)\s*:\s*noqa\b", re.IGNORECASE)
_PYLINT = re.compile(r"#\s*pylint\s*:\s*(?P<what>disable(?:-next)?|skip-file)\b", re.IGNORECASE)
_TYPE_IGNORE = re.compile(r"#\s*(?:type|pyright)\s*:\s*ignore\b(?!\s*\[)", re.IGNORECASE)
_SKIP = (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.ENCODING, tokenize.INDENT, tokenize.DEDENT)


def _comments(raw: str) -> tuple[list[tuple[int, int, str, bool]], int]:
    """(line, column, text, alone on its line) of each comment, and the line of the first statement
    other than the module docstring (0 if none)."""
    out: list[tuple[int, int, str, bool]] = []
    first_statement = 0
    docstring_seen = False
    code_lines: set[int] = set()
    for tok in tokenize.generate_tokens(io.StringIO(raw).readline):
        if tok.type == tokenize.COMMENT:
            out.append((tok.start[0], tok.start[1], tok.string, tok.start[0] not in code_lines))
        elif tok.type not in _SKIP:
            code_lines.update(range(tok.start[0], tok.end[0] + 1))
            if not first_statement:
                if tok.type == tokenize.STRING and not docstring_seen and tok.start[1] == 0:
                    docstring_seen = True
                else:
                    first_statement = tok.start[0]
    return out, first_statement


def analyse_python(raw: str, deviation_pattern: str = DEFAULT_DEVIATION) -> list[tuple[int, str]]:
    """(line, check) of each suppression; a file the tokenizer cannot read has none."""
    try:
        comments, first_statement = _comments(raw)
    except (tokenize.TokenError, SyntaxError):
        return []
    lines = raw.splitlines()
    dev_re = re.compile(deviation_pattern, re.IGNORECASE)

    def deviated(line: int) -> bool:
        return any(dev_re.search(t) for t in lines[max(0, line - 1 - DEVIATION_LOOKBACK):line])

    before_code = (lambda ln: first_statement == 0 or ln < first_statement)
    found: list[tuple[int, str]] = []
    for line, col, text, alone in comments:
        if _FILE_NOQA.search(text):
            found.append((line, "file-wide-suppression"))
        else:
            m = _NOQA.search(text)
            if m and not m.group("codes"):
                found.append((line, "bare-noqa"))
            elif m and not deviated(line):
                found.append((line, "noqa-without-deviation"))
        for p in _PYLINT.finditer(text):
            what = p.group("what").lower()
            if what == "skip-file" or (what == "disable" and alone and col == 0 and before_code(line)):
                found.append((line, "file-wide-suppression"))
            elif not deviated(line):
                found.append((line, "pylint-disable-without-deviation"))
        if _TYPE_IGNORE.search(text):
            found.append((line, "bare-type-ignore"))
    return found


@source_check("python_hidden_finding")
def python_hidden_finding(sf, params: dict):
    """Suppressions of one check id (``check``) in a Python file."""
    cache = sf.__dict__.setdefault("_pyhides", {})
    pattern = params.get("deviation_pattern", DEFAULT_DEVIATION)
    if pattern not in cache:
        cache[pattern] = analyse_python(sf.raw, pattern)
    for line, check in cache[pattern]:
        if check == params["check"]:
            yield line, sf.line_text(line)
