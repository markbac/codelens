"""
Configurable C coding-standard checks (ported from cstdcheck).

Validates C source and header files against 48 configurable rules covering file organisation,
Doxygen headers and comments, layout and formatting (indentation, Allman/K&R/attach braces,
spacing, blank lines), statements and declarations, naming conventions and programming practices.

Every rule can be tuned with its own options, disabled, or recategorised, and individual findings
can be waived inline with a comment on the same or previous line:

    /* cstd-allow: goto-use -- single cleanup exit, see DES-12 */

When run through the CodeLens standards engine (the ``codelens-cstd`` built-in standard), every file
is analysed once and the results are shared by all selected rules, each selecting one rule id:

    check: { type: native, engine: source, match: { name: cstd_check, rule: brace-style, style: allman } }

The module also powers ``codelens standards cstd``, which runs directly on files or directories
using a standalone ``.cstdcheck.yml`` configuration without requiring libclang.
"""

from __future__ import annotations

import bisect
import fnmatch
import json
import re
import textwrap
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from codelens.standards.engines import source_check
from codelens.standards.sourcechecks import SourceFile

ERROR, WARNING = "error", "warning"

PUBLIC_FUNC = r"[A-Za-z][A-Za-z0-9]*_[A-Z][A-Za-z0-9]*"

# rule id -> (default severity, default options)
DEFAULTS: dict[str, tuple[str, dict[str, Any]]] = {
    # file organisation
    "file-name": (WARNING, {}),
    "file-header": (ERROR, {}),
    "file-header-tags": (WARNING, {"tags": [
        "@file", "@brief", "@details", "@date", "@version", "@copyright",
        "@addtogroup"]}),
    "group-close": (WARNING, {}),
    "section-order": (WARNING, {}),
    "function-order": (WARNING, {}),
    "include-guard": (ERROR, {}),
    "guard-name": (WARNING, {}),
    "system-include": (WARNING, {}),
    # layout
    "tabs": (ERROR, {}),
    "line-length": (WARNING, {"max": 80}),
    "indent": (ERROR, {"width": 4}),
    "brace-style": (ERROR, {"style": "allman"}),
    "brace-style-type": (WARNING, {"style": "allman"}),
    "missing-braces": (ERROR, {}),
    "spacing": (WARNING, {}),
    "comment-blank-line": (WARNING, {}),
    "decl-blank-line": (WARNING, {}),
    # statements and declarations
    "one-statement": (ERROR, {}),
    "one-declaration": (WARNING, {}),
    "init-separate": (WARNING, {}),
    "mixed-declarations": (WARNING, {}),
    "shadowing": (WARNING, {}),
    "switch-default": (ERROR, {}),
    "switch-fallthrough": (ERROR, {}),
    "switch-default-break": (WARNING, {}),
    # comments
    "doc-comment": (ERROR, {"include_static": True}),
    "doc-tags": (WARNING, {
        "require_brief": True, "require_params": True,
        "require_return": True, "require_direction": True}),
    "issue-link": (ERROR, {"tags": ["todo", "bug", "warning"]}),
    # naming
    "name-macro": (ERROR, {"pattern": r"[A-Z][A-Z0-9_]*"}),
    "name-type": (WARNING, {
        "pattern": r"[A-Za-z][A-Za-z0-9]*_[A-Z][A-Za-z0-9]*(_t)?"
                   r"|[a-z][a-z0-9_]*_t",
        "require_suffix": False}),
    "name-function": (WARNING, {
        "public_pattern": PUBLIC_FUNC,
        "static_pattern": r"[a-z][A-Za-z0-9]*|[A-Z][A-Za-z0-9]*|"
                          + PUBLIC_FUNC,
        "exempt": ["main"]}),
    "name-variable": (WARNING, {
        "pattern": r"[a-z][a-zA-Z0-9]*",
        "throwaway": list("ijkmncde")}),
    # practices
    "define-type": (WARNING, {}),
    "bool-literal": (WARNING, {}),
    "union-use": (WARNING, {}),
    "goto-use": (WARNING, {}),
    "do-while": (WARNING, {}),
    "magic-number": (WARNING, {"allowed": [0, 1]}),
    "file-scope-data": (WARNING, {}),
    "non-static-function": (WARNING, {"exempt": ["main"]}),
    "assign-condition": (ERROR, {}),
    "chained-assignment": (WARNING, {}),
    "embedded-assignment": (WARNING, {}),
    "parentheses": (WARNING, {}),
    "ternary-parentheses": (WARNING, {}),
    "multiple-returns": (WARNING, {"max": 1}),
    "pointer-check": (WARNING, {}),
}


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

class ConfigError(ValueError):
    """Invalid cstdcheck configuration or rule option."""


CHOICES: dict[tuple[str, str], tuple[str, ...]] = {
    ("brace-style", "style"): ("allman", "kr", "attach"),
    ("brace-style-type", "style"): ("allman", "attach", "any"),
}


class Config:
    def __init__(self, data: dict[str, Any] | None = None):
        data = data or {}
        self.rules: dict[str, dict[str, Any]] = {
            rid: {"enabled": True, "severity": sev, **opts}
            for rid, (sev, opts) in DEFAULTS.items()
        }
        user = data.get("rules") or {}
        if not isinstance(user, dict):
            raise ConfigError("'rules' must be a mapping")
        unknown = sorted(set(user) - set(self.rules))
        if unknown:
            raise ConfigError("unknown rule(s): " + ", ".join(unknown))
        for rid, val in user.items():
            if isinstance(val, bool):
                val = {"enabled": val}
            if val is None:
                continue
            if not isinstance(val, dict):
                raise ConfigError(f"rule '{rid}' must be a mapping or boolean")
            bad = sorted(set(val) - set(self.rules[rid]))
            if bad:
                raise ConfigError(f"rule '{rid}': unknown option(s) " + ", ".join(bad))
            self.rules[rid].update(val)
            for (r, o), allowed in CHOICES.items():
                if r == rid and self.rules[rid][o] not in allowed:
                    raise ConfigError(f"rule '{rid}': {o} must be one of " + ", ".join(allowed))
            if self.rules[rid]["severity"] not in (ERROR, WARNING):
                raise ConfigError(f"rule '{rid}': severity must be 'error' or 'warning'")
        self.exclude: list[str] = list(data.get("exclude") or [])
        self._cache_key: str | None = None

    def on(self, rid: str) -> bool:
        return bool(self.rules[rid]["enabled"])

    def sev(self, rid: str) -> str:
        return str(self.rules[rid]["severity"])

    def opt(self, rid: str, key: str) -> Any:
        return self.rules[rid][key]

    def cache_key(self) -> str:
        if self._cache_key is None:
            self._cache_key = json.dumps(self.rules, sort_keys=True, default=str)
        return self._cache_key


def validate_rule_options(match: dict[str, Any]) -> None:
    """Validate the ``match`` mapping of a ``cstd_check`` rule."""
    rid = match.get("rule")
    if not isinstance(rid, str) or rid not in DEFAULTS:
        raise ConfigError(f"cstd_check requires a known 'rule' id, got {rid!r}")
    opts = {k: v for k, v in match.items() if k not in ("name", "rule")}
    for forbidden, hint in (
        ("enabled", "use exclude_rules or include_ids to enable or disable rules"),
        ("severity", "use include_categories or standards.recategorisation_file to change severity"),
    ):
        if forbidden in opts:
            raise ConfigError(f"rule '{rid}': '{forbidden}' is not a match option ({hint})")
    if opts:
        Config({"rules": {rid: opts}})


def load_config(path: str | Path | None) -> Config:
    if path is None and Path(".cstdcheck.yml").is_file():
        path = Path(".cstdcheck.yml")
    if path is None:
        return Config()
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    if data is not None and not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    return Config(data)


# Documentation used to generate the commented YAML: rule -> (what it checks,
# {option: what it does}). Sections group the rules in the generated file.
SECTIONS: list[tuple[str, list[str]]] = [
    ("File organisation", [
        "file-name", "file-header", "file-header-tags", "group-close",
        "section-order", "function-order", "include-guard", "guard-name",
        "system-include"]),
    ("Layout and formatting", [
        "tabs", "line-length", "indent", "brace-style", "brace-style-type",
        "missing-braces", "spacing", "comment-blank-line",
        "decl-blank-line"]),
    ("Statements and declarations", [
        "one-statement", "one-declaration", "init-separate",
        "mixed-declarations", "shadowing", "switch-default",
        "switch-fallthrough", "switch-default-break"]),
    ("Comments and documentation", [
        "doc-comment", "doc-tags", "issue-link"]),
    ("Naming", [
        "name-macro", "name-type", "name-function", "name-variable"]),
    ("Programming practices", [
        "define-type", "bool-literal", "union-use", "goto-use", "do-while",
        "magic-number", "file-scope-data", "non-static-function",
        "assign-condition", "chained-assignment", "embedded-assignment",
        "parentheses", "ternary-parentheses", "multiple-returns",
        "pointer-check"]),
]

DOCS: dict[str, tuple[str, dict[str, str]]] = {
    "file-name": ("File names are lowercase and end in .c or .h.", {}),
    "file-header": ("File starts with a Doxygen /** ... */ header comment.",
                    {}),
    "file-header-tags": (
        "Header comment contains the listed tags, and @file matches the "
        "real file name.",
        {"tags": "Tags that must appear in the header comment."}),
    "group-close": ("A Doxygen group opened with @{ is closed with @}.", {}),
    "section-order": (
        "The INCLUDES / DEFINES / ... banner comments appear in the order "
        "of the file templates.", {}),
    "function-order": (
        "In .c files, externally visible functions come before static "
        "ones.", {}),
    "include-guard": (
        "Headers have '#ifndef X / #define X 1' and a closing "
        "'#endif /* X */'.", {}),
    "guard-name": (
        "Guard name is the upper-cased file name plus _H "
        "(mod_util.h -> MOD_UTIL_H).", {}),
    "system-include": (
        "Headers do not #include <system headers>. Document the "
        "requirement instead.", {}),
    "tabs": ("No tab characters. Reported once per file with a count.", {}),
    "line-length": ("Lines are not longer than the limit.",
                    {"max": "Maximum characters per line."}),
    "indent": (
        "Statements are indented in whole units, and braces line up with "
        "the statement that owns them.",
        {"width": "Spaces per indentation level."}),
    "brace-style": (
        "Where the opening brace of a function, if, for, while, switch or "
        "bare block goes. The closing brace always starts its own line.",
        {"style": "allman = brace on its own line everywhere. "
                  "kr = own line for functions, same line for control "
                  "statements. attach = same line everywhere. For kr and "
                  "attach, '} else {' and '} while (x);' are allowed."}),
    "brace-style-type": (
        "Where the opening brace of a struct, union or enum goes.",
        {"style": "allman = own line. attach = same line "
                  "('typedef struct Foo {'). any = do not check."}),
    "missing-braces": (
        "if, else, for, while and do bodies are always in braces. Empty "
        "'while (x);' and 'for (...);' loops are allowed.", {}),
    "spacing": (
        "Spaces after commas and around binary operators, between for "
        "clauses and after casts. No space inside ++ or -- and its operand.",
        {}),
    "comment-blank-line": (
        "A block or single-line implementation comment is preceded by a "
        "blank line. Comments mentioning 'fall through' are exempt.", {}),
    "decl-blank-line": (
        "A blank line separates local declarations from the first "
        "statement, and one blank line follows each function.", {}),
    "one-statement": ("At most one statement per line.", {}),
    "one-declaration": ("One variable declared per line (no 'int a, b;').",
                        {}),
    "init-separate": (
        "Locals are not initialised with a literal in the declaration. "
        "Assign in a separate statement. static and const are exempt.", {}),
    "mixed-declarations": (
        "Declarations come at the start of a block, not after statements. "
        "Also flags 'for (int i ...)'.", {}),
    "shadowing": (
        "A local does not reuse the name of a variable or parameter from "
        "an outer scope.", {}),
    "switch-default": ("Every switch has a default case.", {}),
    "switch-fallthrough": (
        "A case that does not end in break, continue, return or goto has "
        "a 'falls through' comment.", {}),
    "switch-default-break": ("A final default case ends with break.", {}),
    "doc-comment": (
        "Every function definition is directly preceded by a Doxygen "
        "/** ... */ comment.",
        {"include_static": "Also require it on static functions."}),
    "doc-tags": (
        "Content of the function doc comment.",
        {"require_brief": "Require @brief.",
         "require_params": "Require an @param for every parameter.",
         "require_return": "Require @return unless the function is void.",
         "require_direction": "Require @param[in], [out] or [in,out]."}),
    "issue-link": (
        "Doxygen @todo, @bug and @warning comments link to the issue "
        "tracker (an http(s) URL or href). The file header is exempt.",
        {"tags": "Doxygen tags that must carry a link."}),
    "name-macro": ("#define names.",
                   {"pattern": "Regex the whole name must match."}),
    "name-type": (
        "typedef names, for example GAT_PropList or errcode_t.",
        {"pattern": "Regex the whole name must match.",
         "require_suffix": "Also require a trailing _t."}),
    "name-function": (
        "Function names. Public functions need a module prefix.",
        {"public_pattern": "Regex for externally visible functions.",
         "static_pattern": "Regex for static functions.",
         "exempt": "Function names that are never checked."}),
    "name-variable": (
        "Variable, parameter and struct member names. Single letters are "
        "only allowed for throw-away names.",
        {"pattern": "Regex the whole name must match. const declarations "
                    "are not checked.",
         "throwaway": "Single-letter names that are allowed."}),
    "define-type": ("Use typedef instead of '#define NAME unsigned char'.",
                    {}),
    "bool-literal": ("A bool is initialised with true/false, not 0/1.", {}),
    "union-use": ("Unions need justification. Waive with a cstd-allow "
                  "comment.", {}),
    "goto-use": ("goto needs justification. Waive with a cstd-allow "
                 "comment.", {}),
    "do-while": ("do-while loops need justification. Waive with a "
                 "cstd-allow comment.", {}),
    "magic-number": (
        "Numeric literals in function bodies should be named constants. "
        "for-loop headers and const or static declarations are exempt.",
        {"allowed": "Literal values that are always fine."}),
    "file-scope-data": (
        "File-scope variables are static (or extern/const).", {}),
    "non-static-function": (
        "A non-static function must be declared in one of the scanned "
        "headers, otherwise it should be static. Only runs when at least "
        "one .h file is scanned.",
        {"exempt": "Function names that are never checked."}),
    "assign-condition": (
        "No bare assignment as a condition. Write "
        "'(f = fopen(...)) != NULL'.", {}),
    "chained-assignment": ("No 'a = b = c'.", {}),
    "embedded-assignment": (
        "No assignment inside a larger expression or call.", {}),
    "parentheses": (
        "Parenthesise mixed operators, for example "
        "'(a == b) && (c == d)'.", {}),
    "ternary-parentheses": (
        "A binary expression before '?' is parenthesised.", {}),
    "multiple-returns": (
        "Limit on return statements per function.",
        {"max": "Maximum return statements allowed."}),
    "pointer-check": (
        "Pointer parameters are checked (NULL compare, if (p), assert) "
        "in the function body.", {}),
}


def _scalar(v: Any) -> str:
    out = yaml.safe_dump(v, default_flow_style=True, width=10_000)
    return out.replace("\n...\n", "").strip()


def default_config_yaml() -> str:
    assert set(DOCS) == set(DEFAULTS), "DOCS and DEFAULTS are out of step"
    assert {r for _, rs in SECTIONS for r in rs} == set(DEFAULTS)
    lines = ["""\
# cstdcheck configuration.
#
# Every rule below can be tuned:
#   enabled   false switches the rule off. 'rule-id: false' also works.
#   severity  'error' fails the run, 'warning' only fails with --strict.
# Other keys are options for that rule and are explained beside each one.
# You only need to list what differs from the defaults shown here.
#
# To waive one finding in the code, add a comment on the same or previous
# line. The comment is the written justification:
#   /* cstd-allow: goto-use, single cleanup exit */

# Glob patterns of files to skip, matched against paths relative to the
# scanned root or current directory, for example ['third_party/*', '*_gen.c'].
exclude: []

rules:"""]
    for title, ids in SECTIONS:
        lines.append(f"\n  # {'-' * 70}\n  # {title}\n  # {'-' * 70}")
        for rid in ids:
            sev, opts = DEFAULTS[rid]
            desc, odocs = DOCS[rid]
            lines.append("")
            lines.append(textwrap.fill(desc, 78, initial_indent="  # ",
                                       subsequent_indent="  # "))
            lines.append(f"  {rid}:")
            lines.append("    enabled: true")
            lines.append(f"    severity: {sev}")
            for k, v in opts.items():
                lines.append(textwrap.fill(odocs[k], 78, initial_indent="    # ",
                                           subsequent_indent="    # "))
                lines.append(f"    {k}: {_scalar(v)}")
    return "\n".join(lines) + "\n"


def print_default_config() -> None:
    print(default_config_yaml(), end="")


# --------------------------------------------------------------------------
# Source preparation
# --------------------------------------------------------------------------

@dataclass
class Finding:
    path: str
    line: int
    rule: str
    severity: str
    message: str


def _blank(out: list[str], a: int, b: int) -> None:
    for k in range(a, b):
        if out[k] != "\n":
            out[k] = " "


def mask(src: str) -> tuple[str, list[tuple[int, int, str]]]:
    """Blank comments and literal contents, keeping offsets and newlines.

    Returns (masked_text, comments) with comments as (start, end, text).
    """
    out = list(src)
    comments: list[tuple[int, int, str]] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            comments.append((i, j, src[i:j]))
            _blank(out, i, j)
            i = j
        elif c == "/" and nxt == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            comments.append((i, j, src[i:j]))
            _blank(out, i, j)
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            for k in range(i + 1, min(j, n)):
                if out[k] != "\n":
                    out[k] = "s"
            i = j + 1
        else:
            i += 1
    return "".join(out), comments


def strip_directives(masked: str) -> tuple[str, list[tuple[int, str]]]:
    """Blank preprocessor lines. Returns (code, [(line_no, text)])."""
    lines = masked.split("\n")
    out: list[str] = []
    directives: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("#"):
            start, text = i, lines[i]
            while text.rstrip().endswith("\\") and i + 1 < len(lines):
                i += 1
                text += "\n" + lines[i]
            directives.append((start + 1, text))
            for k in range(start, i + 1):
                out.append(" " * len(lines[k]))
        else:
            out.append(lines[i])
        i += 1
    return "\n".join(out), directives


def _parse_waiver(comment: str) -> tuple[set[str], list[str]]:
    """Parse ``cstd-allow: ...`` in a comment into ``(waived_rules, unknown_rules)``.

    Accepts ``cstd-allow: rule1, rule2 -- justification`` (everything before ``--`` must be a known
    rule id) as well as ``cstd-allow: rule1, justification`` (stops at the first non-rule word so
    words in the prose cannot waive other rules, and flags an unknown first token).
    """
    m = re.search(r"cstd-allow:\s*(.+?)(?:\*/|$)", comment, re.S)
    if not m:
        return set(), []
    body = m.group(1).splitlines()[0].strip()
    if "--" in body:
        head = body.split("--", 1)[0].strip()
        tokens = [tok for tok in re.split(r"[,\s]+", head) if tok]
        waived = {tok for tok in tokens if tok in DEFAULTS}
        unknown = [tok for tok in tokens if tok not in DEFAULTS]
        return waived, unknown
    tokens = [tok for tok in re.split(r"[,\s]+", body) if tok]
    if not tokens:
        return set(), []
    if tokens[0] not in DEFAULTS:
        return set(), [tokens[0]]
    waived = set()
    for tok in tokens:
        if tok in DEFAULTS:
            waived.add(tok)
        else:
            break
    return waived, []


class Source:
    def __init__(self, path: Path, cfg: Config, text: str | None = None):
        self.path = path
        self.cfg = cfg
        self.is_header = path.suffix == ".h"
        raw_text = path.read_text(encoding="utf-8-sig", errors="replace") if text is None else text
        self.text = raw_text.removeprefix("\ufeff")
        self.lines = self.text.split("\n")
        self.nl = [m.start() for m in re.finditer("\n", self.text)]
        masked, self.comments = mask(self.text)
        self.code, self.directives = strip_directives(masked)
        self.code_lines = self.code.split("\n")
        self.findings: list[Finding] = []
        self.allow: dict[int, set[str]] = {}
        for s, e, t in self.comments:
            rules, unknown = _parse_waiver(t)
            if rules:
                for ln in range(self.line_of(s), self.line_of(e) + 2):
                    self.allow.setdefault(ln, set()).update(rules)
            for bad in unknown:
                self.findings.append(Finding(
                    str(self.path), self.line_of(s), "cstd-allow", WARNING,
                    f"unknown rule '{bad}' in cstd-allow comment",
                ))

    def line_of(self, off: int) -> int:
        return bisect.bisect_left(self.nl, off) + 1

    def indent_of(self, off: int) -> int:
        ls = self.text.rfind("\n", 0, off) + 1
        return len(self.text[ls:]) - len(self.text[ls:].lstrip(" "))

    def at_line_start(self, off: int) -> bool:
        ls = self.text.rfind("\n", 0, off) + 1
        return self.code[ls:off].strip() == ""

    def add(self, rule: str, line: int, msg: str) -> None:
        if not self.cfg.on(rule) or rule in self.allow.get(line, ()):
            return
        self.findings.append(
            Finding(str(self.path), line, rule, self.cfg.sev(rule), msg))


# --------------------------------------------------------------------------
# Structure scan
# --------------------------------------------------------------------------

LABEL = re.compile(r"\s*(?:(?:case\b[^:;{}]*|default)\s*:(?!:)\s*)+")
CONTROL = re.compile(r"(?:else\s+)?(?:if|for|while)\b|else\b|do\b")


@dataclass(eq=False)
class Block:
    kind: str  # func control switch type other linkage
    open: int
    parent: Block | None
    header_indent: int
    line: int
    close: int = -1
    decls: dict[str, int] = field(default_factory=dict)
    seen_stmt: bool = False
    last_decl_line: int = 0
    func: Func | None = None


@dataclass(eq=False)
class Stmt:
    kind: str  # simple or header
    text: str
    off: int    # first char after any case label
    first: int  # first char including labels
    end: int
    block: Block | None


@dataclass(eq=False)
class Func:
    name: str
    line: int
    first: int
    ret: str
    params: list[tuple[str, str]]  # (name, text)
    static: bool
    block: Block | None = None


@dataclass
class Scan:
    blocks: list[Block] = field(default_factory=list)
    stmts: list[Stmt] = field(default_factory=list)
    funcs: list[Func] = field(default_factory=list)


def match_paren(s: str, i: int) -> int:
    depth = 0
    for k in range(i, len(s)):
        if s[k] == "(":
            depth += 1
        elif s[k] == ")":
            depth -= 1
            if depth == 0:
                return k
    return -1


def split_top(s: str, sep: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    cur: list[str] = []
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def parse_params(plist: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    plist = plist.strip()
    if plist in ("", "void"):
        return out
    for p in split_top(plist, ","):
        p = p.strip()
        if p in ("...", ""):
            continue
        fp = re.search(r"\(\s*\*+\s*([A-Za-z_]\w*)\s*\)", p)
        if fp:
            out.append((fp.group(1), p))
            continue
        m = re.search(r"([A-Za-z_]\w*)\s*$", re.sub(r"\[[^\]]*\]", "", p))
        out.append((m.group(1) if m else "", p))
    return out


def parse_func(header: str, line: int, first: int) -> Func | None:
    h = header.strip()
    depth = 0
    k = len(h) - 1
    while k >= 0:
        if h[k] == ")":
            depth += 1
        elif h[k] == "(":
            depth -= 1
            if depth == 0:
                break
        k -= 1
    if k < 0:
        return None
    m = re.search(r"([A-Za-z_]\w*)\s*$", h[:k])
    if not m:
        return None
    return Func(m.group(1), line, first, h[:m.start()],
                parse_params(h[k + 1:-1]),
                bool(re.search(r"\bstatic\b", h[:m.start()])))


def classify(h: str, stack: list[Block]) -> str:
    top = all(b.kind == "linkage" for b in stack)
    if re.fullmatch(r'extern\s+"s*"', h):
        return "linkage"
    if (re.match(r"(?:typedef\b|(?:(?:static|const)\s+)*"
                 r"(?:struct|union|enum)\b)", h) and not h.endswith(")")):
        return "type"
    if re.match(r"(?:else\s+)?switch\b", h):
        return "switch"
    if CONTROL.match(h):
        return "control"
    if top and h.endswith(")"):
        return "func"
    return "other"


def scan_structure(src: Source) -> Scan:
    code, n = src.code, len(src.code)
    sc = Scan()
    stack: list[Block] = []
    start = paren = i = 0
    width: int = int(src.cfg.opt("indent", "width"))

    def emit(kind: str, a: int, b: int) -> None:
        seg = code[a:b]
        if not seg.strip():
            return
        first = a + len(seg) - len(seg.lstrip())
        m = LABEL.match(seg)
        body = seg[m.end():] if m else seg
        text = body.strip()
        if not text:
            return
        off = a + (m.end() if m else 0) + len(body) - len(body.lstrip())
        if src.at_line_start(first):
            ls = src.text.rfind("\n", 0, first) + 1
            lead = src.text[ls:first]
            if "\t" not in lead and len(lead) % width:
                src.add("indent", src.line_of(first),
                        f"indentation is not a multiple of {width} spaces")
        sc.stmts.append(Stmt(kind, text, off, first, b,
                             stack[-1] if stack else None))

    while i < n:
        c = code[i]
        if c in "([":
            paren += 1
        elif c in ")]":
            paren = max(0, paren - 1)
        elif c == ";" and paren == 0:
            emit("simple", start, i)
            start = i + 1
        elif c == "{":
            header = code[start:i]
            h = LABEL.sub("", header, count=1).strip()
            if h.endswith("="):  # initialiser: part of the statement
                depth, j = 0, i
                while j < n:
                    if code[j] == "{":
                        depth += 1
                    elif code[j] == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                i = j + 1
                continue
            kind = classify(h, stack)
            first = start + len(header) - len(header.lstrip())
            line = src.line_of(first)
            blk = Block(kind, i, stack[-1] if stack else None,
                        src.indent_of(first), line)
            if kind != "linkage":
                emit("header", start, i)
            ls = src.text.rfind("\n", 0, i) + 1
            own_line = code[ls:i].strip() == ""
            want_own: bool | None
            if kind == "type":
                rule = "brace-style-type"
                style = src.cfg.opt(rule, "style")
                want_own = None if style == "any" else style == "allman"
            else:
                rule = "brace-style"
                style = src.cfg.opt(rule, "style")
                want_own = style == "allman" or (style == "kr" and kind == "func")
            if kind != "linkage":
                if want_own and not own_line:
                    src.add(rule, src.line_of(i),
                            "opening brace must be on a line by itself")
                elif want_own is False and own_line:
                    src.add(rule, src.line_of(i), "opening brace must be "
                            "on the same line as its statement")
                elif own_line and i - ls != blk.header_indent:
                    src.add("indent", src.line_of(i),
                            "opening brace must align with the start of "
                            "its statement")
            if kind == "func":
                f = parse_func(h, line, first)
                if f:
                    f.block, blk.func = blk, f
                    for pname, _ in f.params:
                        if pname:
                            blk.decls[pname] = line
                    sc.funcs.append(f)
            sc.blocks.append(blk)
            stack.append(blk)
            start = i + 1
        elif c == "}":
            if stack:
                blk = stack.pop()
                blk.close = i
                if blk.kind not in ("type", "linkage"):
                    ls = src.text.rfind("\n", 0, i) + 1
                    le = src.text.find("\n", i)
                    le = n if le < 0 else le
                    rest = code[i + 1:le].strip()
                    style = src.cfg.opt("brace-style", "style")
                    cuddle = (style != "allman"
                              and bool(re.match(r"(?:else|while)\b", rest)))
                    if code[ls:i].strip() or (rest and not cuddle):
                        src.add("brace-style", src.line_of(i),
                                "closing brace must start its own line"
                                + ("" if style == "allman" else
                                   " (only 'else' or 'while' may follow)"))
                    elif i - ls != blk.header_indent:
                        src.add("indent", src.line_of(i),
                                "closing brace must align with the start of "
                                "its statement")
            start = i + 1
            paren = 0
        i += 1
    return sc


# --------------------------------------------------------------------------
# Declarations
# --------------------------------------------------------------------------

BUILTIN = {"int", "char", "short", "long", "float", "double", "void",
           "unsigned", "signed", "bool"}
NOT_TYPES = {"return", "goto", "else", "case", "default", "break", "continue",
             "sizeof", "typedef", "if", "for", "while", "do", "switch"}
DECL_RE = re.compile(r"""
    ^((?:(?:static|const|volatile|register|extern|inline)\s+)*)
    ((?:struct|union|enum)\s+\w+
     |(?:unsigned|signed)(?:\s+(?:long|short|int|char))*
     |long(?:\s+long)?(?:\s+(?:int|double))?
     |short(?:\s+int)?
     |[A-Za-z_]\w*)
    ((?:\s+(?:const|volatile))*)
    \s*(\*[\s*]*(?:(?:const|volatile)\s+)*|\s)\s*
    ([A-Za-z_]\w*)\s*(.*)$""", re.X | re.S)


@dataclass
class Decl:
    quals: set[str]
    typ: str
    names: list[str]
    init: str | None
    text: str


def parse_decl(text: str) -> Decl | None:
    m = DECL_RE.match(text)
    if not m:
        return None
    quals, typ, _, _, name, rest = m.groups()
    if (typ in NOT_TYPES or name in BUILTIN or name in NOT_TYPES
            or rest.lstrip().startswith("(")):
        return None
    parts = split_top(name + rest, ",")
    names = [name]
    for p in parts[1:]:
        mm = re.match(r"\s*\**\s*([A-Za-z_]\w*)", p)
        if mm:
            names.append(mm.group(1))
    init = None
    top = split_top(parts[0], "=")
    if len(top) > 1:
        init = top[1].strip()
    return Decl(set(quals.split()), typ, names, init, text)


LITERAL_INIT = re.compile(
    r"[-+]?\d[\w.]*|'s*'|\"s*\"|NULL|TRUE|FALSE|true|false")
NUM = re.compile(r"(?<![\w.])(?:0[xX][0-9A-Fa-f]+|(?:\d+\.\d*|\.\d+|\d+)"
                 r"(?:[eE][+-]?\d+)?)[uUlLfF]*(?![\w.])")


# --------------------------------------------------------------------------
# Expression checks
# --------------------------------------------------------------------------

@dataclass
class _Frame:
    ops: set[str] = field(default_factory=set)
    seg: list[str] = field(default_factory=list)
    assigns: int = 0


def expr_issues(expr: str, allow_assign: bool = False) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    def close_frame(fr: _Frame) -> None:
        ops = fr.ops
        mixed = (("&&" in ops and "||" in ops)
                 or bool(ops & {"&&", "||"} and ops & {"cmp", "bit"})
                 or {"cmp", "bit"} <= ops)
        if mixed:
            out.append(("parentheses", "mixed operators need explicit "
                        "parentheses, e.g. (a == b) && (c == d)"))

    stack = [_Frame()]
    i, n = 0, len(expr)
    while i < n:
        c, two, fr = expr[i], expr[i:i + 2], stack[-1]
        if c in "([":
            stack.append(_Frame())
            fr.seg.append("()")
        elif c in ")]":
            if len(stack) > 1:
                close_frame(stack.pop())
        elif c in ",;":
            close_frame(fr)
            stack[-1] = _Frame()
        elif two in ("&&", "||"):
            fr.ops.add(two)
            fr.seg.append(two)
            i += 1
        elif two in ("==", "!=", "<=", ">="):
            fr.ops.add("cmp")
            fr.seg.append(two)
            i += 1
        elif two in ("->", "<<", ">>", "++", "--"):
            fr.seg.append(two)
            i += 1
        elif two in ("+=", "-=", "*=", "/=", "%=", "|=", "&=", "^="):
            fr.assigns += 1
            fr.seg = []
            i += 1
        elif c in "<>":
            fr.ops.add("cmp")
            fr.seg.append(c)
        elif c in "|&":
            prev = expr[:i].rstrip()[-1:]
            if prev and (prev.isalnum() or prev in "_)]"):
                fr.ops.add("bit")
            fr.seg.append(c)
        elif c == "=":
            fr.assigns += 1
            if len(stack) > 1 and not allow_assign:
                out.append(("embedded-assignment",
                            "assignment embedded in an expression, split "
                            "it into its own statement"))
            if fr.assigns == 2:
                out.append(("chained-assignment",
                            "assign one variable per statement"))
            fr.seg = []
        elif c == "?":
            seg = "".join(fr.seg)
            if re.search(r"&&|\|\||==|!=|<=|>=|(?<![<>-])[<>](?![<>])", seg):
                out.append(("ternary-parentheses",
                            "a binary expression before '?' must be "
                            "parenthesised"))
            fr.seg = []
        elif c == ":":
            fr.seg = []
        else:
            fr.seg.append(c)
        i += 1
    while stack:
        close_frame(stack.pop())
    return out


# --------------------------------------------------------------------------
# Individual checks
# --------------------------------------------------------------------------

SPACED = re.compile(
    r"<<=|>>=|==|!=|<=|>=|&&|\|\||<<|>>|\+=|-=|\*=|/=|%=|&=|\|=|\^="
    r"|(?<![=!<>+\-*/%&|^])=(?!=)|(?<![<>\-])[<>](?![<>=])"
    r"|(?<!\|)\|(?![|=])|\^(?!=)|%(?!=)|(?<!\+)\+(?![+=])"
    r"|(?<!-)-(?![-=>])|/(?!=)")
CAST = re.compile(
    r"(?<!\w)\(\s*(?:(?:const|volatile|unsigned|signed|struct|union|enum)"
    r"\s+)*(?:void|char|short|int|long|float|double|bool|size_t|u?int\d+_t"
    r"|[A-Za-z_]\w*_t)(?:\s+(?:const|volatile))*\s*\**\s*\)(?=[\w(&*\-])")


def check_text(src: Source) -> None:
    cfg = src.cfg
    tabs = [i + 1 for i, ln in enumerate(src.lines) if "\t" in ln]
    if tabs:
        src.add("tabs", tabs[0], f"{len(tabs)} line(s) contain tabs, use "
                "spaces (first at this line)")
    limit: int = int(cfg.opt("line-length", "max"))
    for i, ln in enumerate(src.lines, 1):
        if len(ln.rstrip("\r")) > limit:
            src.add("line-length", i,
                    f"line is {len(ln.rstrip(chr(13)))} characters, "
                    f"limit is {limit}")
    for i, line in enumerate(src.code_lines, 1):
        for m in SPACED.finditer(line):
            op, s, e = m.group(), m.start(), m.end()
            if op in "+-":
                before = line[:s].rstrip()
                if (not re.search(r"[\w)\]]$", before)
                        or re.search(r"\b(?:return|case|else|do|sizeof)$",
                                     before)
                        or re.search(r"(?<![\w.])\d[\w.]*[eE]$", before)):
                    continue
            if not ((s == 0 or line[s - 1].isspace())
                    and (e >= len(line) or line[e].isspace())):
                src.add("spacing", i, f"binary operator '{op}' needs a "
                        "space on each side")
                break
        if re.search(r",(?=\S)", line):
            src.add("spacing", i, "missing space after comma")
        if re.search(r"\w\s+(?:\+\+|--)(?=\s*[;),])|(?:\+\+|--)\s+\w", line):
            src.add("spacing", i, "no space between a unary operator and "
                    "its operand")
        fm = re.search(r"\bfor\s*\(", line)
        if fm and re.search(r";(?=[^\s;)])", line[fm.end():]):
            src.add("spacing", i, "separate for-statement expressions "
                    "with a space")
        if CAST.search(line):
            src.add("spacing", i, "a cast must be followed by a space")
    # blank line before block and single-line implementation comments
    for s, _e, t in src.comments:
        if (t.startswith(("/**", "/*!", "///")) or s == 0
                or "fall" in t.lower()):
            continue
        lineno = src.line_of(s)
        if not src.at_line_start(s) or lineno < 2:
            continue
        prev_raw = src.lines[lineno - 2].strip()
        prev_code = src.code_lines[lineno - 2].strip()
        if prev_code and not prev_code.endswith("{") and prev_raw:
            src.add("comment-blank-line", lineno,
                    "a block or single-line comment must be preceded by "
                    "a blank line")


def check_file_header(src: Source) -> None:
    name = src.path.name
    if name != name.lower() or src.path.suffix not in (".c", ".h"):
        src.add("file-name", 1, "new file names should be lowercase with "
                "a .c or .h extension")
    stripped = src.text.lstrip()
    if not stripped.startswith("/**"):
        src.add("file-header", 1,
                "file must begin with a Doxygen header comment")
        return
    hdr = next((t for _s, _e, t in src.comments), "")
    for tag in src.cfg.opt("file-header-tags", "tags"):
        if tag not in hdr:
            src.add("file-header-tags", 1, f"file header lacks {tag}")
    m = re.search(r"@file\s+(\S+)", hdr)
    if m and m.group(1) != name:
        src.add("file-header-tags", 1,
                f"@file says '{m.group(1)}' but the file is '{name}'")
    if "@{" in hdr and not any("@}" in t for _, _, t in src.comments):
        src.add("group-close", 1, "Doxygen group opened with @{ is never "
                "closed with @}")


def check_directives(src: Source) -> None:
    for line, text in src.directives:
        m = re.match(r"\s*#\s*define\s+(\w+)(\([^)]*\))?\s*(.*)", text, re.S)
        if m:
            name, _, body = m.groups()
            if not re.fullmatch(src.cfg.opt("name-macro", "pattern"), name):
                src.add("name-macro", line, f"macro '{name}' should be "
                        "upper case")
            if re.match(r"(?:unsigned|signed|int|char|short|long|float|"
                        r"double|struct|union|enum|void|u?int\d+_t)\b",
                        body) and not m.group(2):
                src.add("define-type", line, f"use typedef instead of "
                        f"#define for the type '{name}'")
        if src.is_header and re.match(r"\s*#\s*include\s*<", text):
            src.add("system-include", line, "headers should not include "
                    "system headers, document the requirement instead")
    if not src.is_header:
        return
    d = src.directives
    guard: tuple[int, str] | None = None
    for idx_i, (_, t) in enumerate(d):
        gm = re.match(r"\s*#\s*ifndef\s+(\w+)", t)
        if gm:
            guard = (idx_i, gm.group(1))
            break
    if guard is None:
        src.add("include-guard", 1, "header lacks an #ifndef include guard")
        return
    idx, name = guard
    line = d[idx][0]
    dm = (re.match(r"\s*#\s*define\s+(\w+)(?:\s+(\S+))?", d[idx + 1][1])
          if idx + 1 < len(d) else None)
    if not dm or dm.group(1) != name:
        src.add("include-guard", line, f"#ifndef {name} must be followed "
                f"by #define {name} 1")
    elif dm.group(2) != "1":
        src.add("include-guard", line, f"use '#define {name} 1'")
    expected = re.sub(r"[^A-Za-z0-9]", "_", src.path.stem).upper() + "_H"
    if name != expected:
        src.add("guard-name", line, f"guard should be {expected}")
    last = next((x for x in reversed(d) if re.match(r"\s*#\s*endif", x[1])),
                None)
    if not last or f"/* {name} */" not in src.lines[last[0] - 1]:
        src.add("include-guard", last[0] if last else line,
                f"closing #endif should read '#endif /* {name} */'")


def check_sections(src: Source, sc: Scan) -> None:
    order = (["INCLUDES", "MACROS AND DEFINES", "TYPEDEFS",
              "EXPORTED VARIABLES", "GLOBAL FUNCTION PROTOTYPES"]
             if src.is_header else
             ["INCLUDES", "DEFINES", "LOCAL DATA TYPES",
              "LOCAL FUNCTION PROTOTYPES", "LOCAL DATA", "GLOBAL FUNCTIONS",
              "LOCAL FUNCTIONS"])
    last = -1
    for s, _e, t in src.comments:
        m = re.fullmatch(r"/\*{10,}\s*\*\s*([A-Z][A-Z ]+?)\s*\*{10,}/", t,
                         re.S)
        if m and m.group(1) in order:
            pos = order.index(m.group(1))
            if pos < last:
                src.add("section-order", src.line_of(s),
                        f"section '{m.group(1)}' is out of order")
            last = max(last, pos)
    if not src.is_header:
        seen_static: Func | None = None
        for f in sc.funcs:
            if f.static:
                seen_static = seen_static or f
            elif seen_static:
                src.add("function-order", f.line,
                        f"externally visible function '{f.name}' is after "
                        f"static function '{seen_static.name}'")
                break


def doc_before(src: Source, off: int) -> str | None:
    for _s, e, t in reversed(src.comments):
        if e <= off:
            if src.code[e:off].strip():
                return None
            return t if t.startswith(("/**", "/*!", "///")) else ""
    return None


def check_functions(src: Source, sc: Scan, ctx: dict[str, set[str] | None]) -> None:
    cfg = src.cfg
    for f in sc.funcs:
        blk = f.block
        if blk is None or blk.close < 0:
            continue
        body = src.code[blk.open + 1:blk.close]
        # documentation
        doc = doc_before(src, f.first)
        if not doc:
            if not f.static or cfg.opt("doc-comment", "include_static"):
                src.add("doc-comment", f.line, f"function '{f.name}' lacks "
                        "a Doxygen comment")
        else:
            o = cfg.rules["doc-tags"]
            if o["require_brief"] and not re.search(r"[@\\]brief\b", doc):
                src.add("doc-tags", f.line, f"'{f.name}': missing @brief")
            if o["require_params"]:
                for pname, _ in f.params:
                    pm = re.search(
                        r"[@\\]param(\[[a-z,]+\])?\s+" + re.escape(pname)
                        + r"\b", doc)
                    if not pm:
                        src.add("doc-tags", f.line,
                                f"'{f.name}': missing @param for '{pname}'")
                    elif o["require_direction"] and not pm.group(1):
                        src.add("doc-tags", f.line,
                                f"'{f.name}': @param {pname} lacks "
                                "[in], [out] or [in,out]")
            ret = re.sub(r"\b(static|inline|extern|const)\b", "", f.ret)
            if (o["require_return"] and ret.strip() != "void"
                    and not re.search(r"[@\\]returns?\b", doc)):
                src.add("doc-tags", f.line, f"'{f.name}': missing @return")
        # naming
        n = cfg.rules["name-function"]
        if f.name not in n["exempt"]:
            pat = n["static_pattern"] if f.static else n["public_pattern"]
            if not re.fullmatch(pat, f.name):
                kind = "static" if f.static else "externally visible"
                src.add("name-function", f.line,
                        f"{kind} function '{f.name}' does not match "
                        f"/{pat}/")
        # export discipline
        headers = ctx["headers"]
        if (not f.static and headers is not None
                and f.name not in cfg.opt("non-static-function", "exempt")
                and f.name not in headers):
            src.add("non-static-function", f.line,
                    f"'{f.name}' is not declared in any scanned header, "
                    "make it static")
        # returns
        rets = [m.start() for m in re.finditer(r"\breturn\b", body)]
        limit: int = int(cfg.opt("multiple-returns", "max"))
        if len(rets) > limit:
            src.add("multiple-returns",
                    src.line_of(blk.open + 1 + rets[limit]),
                    f"'{f.name}' has {len(rets)} return statements, "
                    f"at most {limit} allowed")
        # pointer validity
        for pname, ptext in f.params:
            if not pname or ("*" not in ptext and "[" not in ptext):
                continue
            p = re.escape(pname)
            pat = (rf"\b{p}\s*(?:==|!=)|(?:==|!=)\s*{p}\b|!\s*{p}\b"
                   rf"|\bassert\w*\s*\(\s*{p}\b|\b(?:if|while)\s*\(\s*{p}"
                   rf"\s*\)|&&\s*{p}\b|\b{p}\s*&&|\|\|\s*{p}\b|\b{p}\s*\|\|")
            if not re.search(pat, body):
                src.add("pointer-check", f.line,
                        f"pointer parameter '{pname}' of '{f.name}' is "
                        "not checked for validity")
        # blank line after function
        end_line = src.line_of(blk.close)
        if end_line < len(src.lines) and src.lines[end_line].strip():
            src.add("decl-blank-line", end_line, "leave a blank line "
                    "between functions")


def check_keywords(src: Source) -> None:
    code, n = src.code, len(src.code)

    def skip_ws(j: int) -> int:
        while j < n and code[j].isspace():
            j += 1
        return j

    for m in re.finditer(r"\b(if|for|while|else|do)\b", code):
        kw, ln = m.group(1), src.line_of(m.start())
        j = skip_ws(m.end())
        if kw in ("if", "for", "while"):
            if j >= n or code[j] != "(":
                continue
            k = match_paren(code, j)
            if k < 0:
                continue
            nxt = code[skip_ws(k + 1):skip_ws(k + 1) + 1]
            if nxt == "{" or (nxt == ";" and kw != "if"):
                continue
            src.add("missing-braces", ln,
                    f"'{kw}' body must be enclosed in braces")
        elif kw == "else":
            if code.startswith("if", j) or code[j:j + 1] == "{":
                continue
            src.add("missing-braces", ln, "'else' body must be enclosed "
                    "in braces")
        else:
            src.add("do-while", ln, "do-while loops need strong "
                    "justification (cstd-allow: do-while)")
            if code[j:j + 1] != "{":
                src.add("missing-braces", ln, "'do' body must be enclosed "
                        "in braces")
    for kw, rule in (("goto", "goto-use"), ("union", "union-use")):
        for m in re.finditer(rf"\b{kw}\b", code):
            src.add(rule, src.line_of(m.start()),
                    f"'{kw}' needs strong justification "
                    f"(cstd-allow: {rule})")


def check_switches(src: Source, sc: Scan) -> None:
    for blk in sc.blocks:
        if blk.kind != "switch" or blk.close < 0:
            continue
        body = src.code[blk.open + 1:blk.close]
        base = blk.open + 1
        labels: list[tuple[int, int, bool]] = []
        depth, i = 0, 0
        lab = re.compile(r"\b(?:case\b[^:;{}]*?:(?!:)|default\s*:)")
        while i < len(body):
            ch = body[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif depth == 0 and ch in "cd":
                m = lab.match(body, i)
                if m and (i == 0 or not (body[i - 1].isalnum()
                                         or body[i - 1] == "_")):
                    labels.append((m.start(), m.end(),
                                   m.group().startswith("default")))
                    i = m.end()
                    continue
            i += 1
        if not any(d for _, _, d in labels):
            src.add("switch-default", blk.line,
                    "switch must have a default case")
        for k, (ls, le, is_default) in enumerate(labels):
            end = labels[k + 1][0] if k + 1 < len(labels) else len(body)
            seg = body[le:end]
            if not seg.strip():
                continue
            ends = re.search(
                r"(?:\bbreak|\bcontinue|\breturn\b[^;{}]*|\bgoto\s+\w+)"
                r"\s*;\s*(?:\}\s*)*$", seg)
            if k + 1 < len(labels) and not ends:
                a, b = base + le, base + end
                ok = any(a <= s < b and "fall" in t.lower()
                         for s, _, t in src.comments)
                if not ok:
                    src.add("switch-fallthrough",
                            src.line_of(base + labels[k + 1][0]),
                            "case falls through, add /* falls through */")
            if k + 1 == len(labels) and is_default and not ends:
                src.add("switch-default-break", src.line_of(base + ls),
                        "end the default case with break")


def check_typedefs(src: Source) -> None:
    code = src.code
    o = src.cfg.rules["name-type"]
    for m in re.finditer(r"\btypedef\b", code):
        depth, j = 0, m.end()
        while j < len(code):
            if code[j] == "{":
                depth += 1
            elif code[j] == "}":
                depth -= 1
            elif code[j] == ";" and depth == 0:
                break
            j += 1
        flat = code[m.end():j]
        while "{" in flat:
            flat = re.sub(r"\{[^{}]*\}", " ", flat)
        fp = re.search(r"\(\s*\*+\s*([A-Za-z_]\w*)\s*\)\s*\(", flat)
        mm = fp or re.search(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*$", flat)
        if not mm:
            continue
        name = mm.group(1)
        ok = bool(re.fullmatch(o["pattern"], name)) and (
            not o["require_suffix"] or name.endswith("_t"))
        if not ok:
            src.add("name-type", src.line_of(m.start()),
                    f"type '{name}' does not match /{o['pattern']}/"
                    + (" and must end in _t" if o["require_suffix"] else ""))


def check_comments(src: Source) -> None:
    tags = "|".join(src.cfg.opt("issue-link", "tags"))
    if not tags:
        return
    for s, _e, t in src.comments:
        if "@file" in t:
            continue
        for m in re.finditer(rf"[@\\](?:{tags})\b", t):
            if not re.search(r"https?://|href\s*=", t):
                src.add("issue-link", src.line_of(s + m.start()),
                        f"{m.group()} must link to an issue tracker item")
                break


BODY_KINDS = ("func", "control", "switch", "other")


def check_statements(src: Source, sc: Scan) -> None:
    cfg = src.cfg
    vpat: str = str(cfg.opt("name-variable", "pattern"))
    throwaway = set(cfg.opt("name-variable", "throwaway"))
    allowed = {float(x) for x in cfg.opt("magic-number", "allowed")}
    globals_: set[str] = set()
    prev: Stmt | None = None

    def name_ok(name: str, line: int, quals: set[str]) -> None:
        if "const" in quals or not name:
            return
        if len(name) == 1:
            if name not in throwaway:
                src.add("name-variable", line, f"one-character name "
                        f"'{name}' is only for throw-away variables")
        elif not re.fullmatch(vpat, name):
            src.add("name-variable", line,
                    f"variable '{name}' does not match /{vpat}/")

    for f in sc.funcs:
        for pname, _ in f.params:
            name_ok(pname, f.line, set())

    for st in sc.stmts:
        blk = st.block
        top = blk is None or blk.kind == "linkage"
        inbody = blk is not None and blk.kind in BODY_KINDS
        line = src.line_of(st.first)
        text = st.text
        if st.kind == "simple":
            if prev and src.line_of(prev.end) == line:
                src.add("one-statement", line,
                        "at most one statement per line")
            prev = st
        else:
            prev = None
        d = (parse_decl(text) if st.kind == "simple"
             and not text.startswith("typedef") else None)
        skip_magic = False
        if d:
            if len(d.names) > 1:
                src.add("one-declaration", line,
                        "declare one variable per line")
            for nm in d.names:
                name_ok(nm, line, d.quals)
            if top:
                if (not d.quals & {"static", "extern", "const"}
                        and "(" not in text):
                    src.add("file-scope-data", line,
                            f"'{d.names[0]}' is file-scope data, make it "
                            "static or justify it")
                globals_.update(d.names)
            elif inbody and blk is not None:
                if blk.seen_stmt:
                    src.add("mixed-declarations", line,
                            "declare variables at the start of the block")
                for nm in d.names:
                    b: Block | None = blk
                    while b:
                        if nm in b.decls:
                            src.add("shadowing", line, f"'{nm}' hides a "
                                    f"declaration from line {b.decls[nm]}")
                            break
                        b = b.parent
                    else:
                        if nm in globals_:
                            src.add("shadowing", line,
                                    f"'{nm}' hides a file-scope variable")
                    blk.decls[nm] = line
                blk.last_decl_line = src.line_of(st.end)
                if (d.init and not d.quals & {"static", "const"}
                        and LITERAL_INIT.fullmatch(d.init)):
                    src.add("init-separate", line, "initialise in a "
                            "separate statement after the declaration")
                    skip_magic = True
                if d.typ == "bool" and d.init in ("0", "1"):
                    src.add("bool-literal", line,
                            "assign TRUE/FALSE (true/false) to a bool")
            continue_checks = inbody
        else:
            continue_checks = inbody
            if inbody and blk is not None:
                if not blk.seen_stmt and blk.last_decl_line:
                    gap = src.lines[blk.last_decl_line:line - 1]
                    if not any(not g.strip() for g in gap):
                        src.add("decl-blank-line", line, "leave a blank "
                                "line between declarations and the first "
                                "statement")
                blk.seen_stmt = True
        if not continue_checks:
            continue
        # expression level checks
        m = re.match(r"(?:else\s+)?(if|while|switch|for)\s*\(", text)
        if m:
            kw = m.group(1)
            op = m.end() - 1
            cl = match_paren(text, op)
            if cl < 0:
                continue
            cond = text[op + 1:cl]
            if kw == "for":
                clauses = split_top(cond, ";")
                test = clauses[1] if len(clauses) > 1 else ""
                if re.match(r"\s*(?:const\s+)?(?:unsigned\s+|signed\s+)?"
                            r"(?:int|char|short|long|size_t|u?int\d+_t|float"
                            r"|double|bool)\b", clauses[0]):
                    src.add("mixed-declarations", line, "declare the loop "
                            "index at the start of the block")
                parts = clauses
            else:
                test, parts = cond, [cond]
            if (re.search(r"(?<![=!<>+\-*/%&|^])=(?!=)|[+\-*/%&|^]=", test)
                    and not re.search(r"==|!=|<=|>=|(?<![<>-])[<>](?![<>])",
                                      test)):
                src.add("assign-condition", line, "assignment in a "
                        "condition, compare explicitly: "
                        "(x = f()) != NULL")
            issues: list[tuple[str, str]] = []
            for p in parts:
                issues += expr_issues(p, allow_assign=True)
            rest = text[cl + 1:]
            if rest.strip():
                issues += expr_issues(rest)
            skip_magic = skip_magic or kw == "for"
            scan_text = cond if kw != "for" else ""
        else:
            body = re.sub(r"^return\b", "", text)
            issues = expr_issues(body)
            scan_text = "" if (d and d.quals & {"const", "static"}) \
                or "{" in text else body
            if skip_magic or (d and d.init is not None
                              and LITERAL_INIT.fullmatch(d.init)):
                scan_text = ""
        for rule, msg in issues:
            src.add(rule, line, msg)
        for nm_m in NUM.finditer(scan_text):
            token = nm_m.group()
            if token[:2].lower() == "0x":
                raw = token.rstrip("uUlL")
                try:
                    val = float(int(raw, 16))
                except ValueError:
                    continue
            else:
                raw = token.rstrip("uUlLfF")
                try:
                    val = float(raw)
                except ValueError:
                    continue
            if val not in allowed:
                src.add("magic-number", line, f"literal {token} "
                        "should be a named constant")
                break


# --------------------------------------------------------------------------
# Driver & CodeLens source_check integration
# --------------------------------------------------------------------------

def check_source(src: Source, ctx: dict[str, set[str] | None]) -> None:
    check_text(src)
    check_file_header(src)
    check_directives(src)
    check_comments(src)
    sc = scan_structure(src)
    check_sections(src, sc)
    check_keywords(src)
    check_typedefs(src)
    check_switches(src, sc)
    check_statements(src, sc)
    check_functions(src, sc, ctx)


def _is_excluded(path: Path, root: Path | None, patterns: list[str]) -> bool:
    if not patterns:
        return False
    if root is not None:
        rel = path.relative_to(root).as_posix()
        for raw_pat in patterns:
            pat = raw_pat.replace("\\", "/")
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, "*/" + pat):
                return True
            if not root.is_absolute() and fnmatch.fnmatch(path.as_posix(), pat):
                return True
        return False
    target = path.as_posix()
    for raw_pat in patterns:
        pat = raw_pat.replace("\\", "/")
        if fnmatch.fnmatch(target, pat) or (not path.is_absolute() and fnmatch.fnmatch(target, "*/" + pat)):
            return True
    return False


def collect(paths: Iterable[str | Path], exclude: Iterable[str]) -> list[Path]:
    files: list[Path] = []
    patterns = list(exclude)
    for p in map(Path, paths):
        if p.is_dir():
            found = sorted(q for q in p.rglob("*") if q.suffix in (".c", ".h"))
            files += [f for f in found if not _is_excluded(f, p, patterns)]
        elif not _is_excluded(p, None, patterns):
            files.append(p)
    return files


def header_functions(sources: Iterable[SourceFile]) -> set[str] | None:
    """Function names declared in scanned ``.h`` files, or None when no headers were scanned."""
    headers = [sf for sf in sources if sf.path.suffix == ".h"]
    if not headers:
        return None
    names: set[str] = set()
    for sf in headers:
        masked, _ = mask(sf.raw)
        code, _ = strip_directives(masked)
        names.update(m.group(1) for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", code))
    return names


def _dedupe(findings: Iterable[Finding]) -> list[Finding]:
    seen: set[tuple[str, int, str, str]] = set()
    out: list[Finding] = []
    for f in sorted(findings, key=lambda x: (x.path, x.line, x.rule)):
        key = (f.path, f.line, f.rule, f.message)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def run_files(paths: Iterable[str | Path], cfg: Config) -> tuple[list[Path], list[Finding]]:
    """Run cstdcheck directly on file/directory paths with a ``Config``."""
    files = collect(paths, cfg.exclude)
    sources = [Source(f, cfg) for f in files]
    headers = [s for s in sources if s.is_header]
    ctx: dict[str, set[str] | None] = {"headers": None}
    if headers:
        ctx["headers"] = {
            m.group(1) for s in headers
            for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", s.code)
        }
    findings: list[Finding] = []
    for s in sources:
        check_source(s, ctx)
        findings += s.findings
    return files, _dedupe(findings)


def build_config_from_rules(rules: Iterable[Any]) -> Config | None:
    """Build one shared ``Config`` from all ``cstd_check`` rules in a batch, or None if there are none."""
    overrides: dict[str, dict[str, Any]] = {}
    found = False
    for rule in rules:
        for check in getattr(rule, "native_checks", ()):
            if check.engine == "source" and check.match.get("name") == "cstd_check":
                found = True
                rid = str(check.match["rule"])
                opts = {k: v for k, v in check.match.items() if k not in ("name", "rule")}
                if opts:
                    overrides.setdefault(rid, {}).update(opts)
    if not found:
        return None
    return Config({"rules": overrides} if overrides else None)


def analyse(sf: SourceFile, cfg: Config | None = None,
            header_funcs: set[str] | None = None) -> list[Finding]:
    """Run all cstdcheck rules on one ``SourceFile``, cached on the SourceFile."""
    cfg = cfg or Config()
    cache: dict[tuple[str, frozenset[str] | None], list[Finding]] = sf.__dict__.setdefault("_cstd_findings", {})
    key = (cfg.cache_key(), frozenset(header_funcs) if header_funcs is not None else None)
    if key not in cache:
        src = Source(sf.path, cfg, text=sf.raw)
        check_source(src, {"headers": header_funcs})
        cache[key] = _dedupe(src.findings)
    return cache[key]


@source_check("cstd_check")
def cstd_check(sf: SourceFile, params: dict[str, Any]) -> Iterator[tuple[int, str]]:
    """Findings of one cstdcheck rule (``rule``), honouring any rule options in ``params``."""
    rid = str(params["rule"])
    cfg: Config | None = sf.__dict__.get("_cstd_config")
    if cfg is None:
        opts = {k: v for k, v in params.items() if k not in ("name", "rule")}
        cfg = Config({"rules": {rid: opts}} if opts else None)
    header_funcs: set[str] | None = sf.__dict__.get("_cstd_header_funcs")
    for f in analyse(sf, cfg, header_funcs):
        if f.rule == rid:
            yield f.line, sf.line_text(f.line)
