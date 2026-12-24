"""Python front end (#142): per-function metrics from the standard ``ast`` module, no libclang.

Fills the same ``FunctionMetrics`` as the C walker and counts the same way, so the two languages
can share thresholds, hotspots and reports:

- cyclomatic: 1 + each branch (``if``/``elif``, loops, ``except`` handlers, conditional
  expressions, comprehension ``if`` and extra ``for`` clauses, ``match`` cases other than a final
  ``case _``) + each extra ``and``/``or`` operand.
- cognitive: each branch adds 1 + its nesting and nests what it contains; each extra
  ``and``/``or`` operand adds 1 (as ``ast_walker`` does for ``&&`` and ``||``).
- block depth: the function body is depth 1; each nested block adds 1.
- loc: physical lines from ``def`` to the end of the body, like the C extent.

Nested functions and classes are separate functions (qualified like ``__qualname__``); lambdas are
part of the function they are written in.
"""

from __future__ import annotations

import ast
import bisect
import keyword
import tokenize
from collections import Counter
from dataclasses import dataclass, field
from typing import cast
from pathlib import Path

from codelens.metrics.formulas import halstead, maintainability_index
from codelens.model.project import FunctionMetrics

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass
class PyFileResult:
    functions: list[FunctionMetrics]
    imports: list[str]                 # dotted names; relative imports keep their leading dots
    module_documented: bool
    diagnostics: list[dict] = field(default_factory=list)


def _is_wildcard(case: ast.match_case, last: bool) -> bool:
    p = case.pattern
    return last and case.guard is None and isinstance(p, ast.MatchAs) and p.pattern is None and p.name is None


class _Scorer:
    """Complexity, depth and returns of one function body, stopping at nested defs and classes."""

    def __init__(self):
        self.cc = 1
        self.cognitive = 0
        self.max_depth = 0
        self.returns = 0

    def branch(self, nesting: int) -> None:
        self.cc += 1
        self.cognitive += 1 + nesting

    def block(self, stmts: list, nesting: int, depth: int) -> None:
        if stmts:
            self.max_depth = max(self.max_depth, depth)
        for s in stmts:
            self.visit(s, nesting, depth)

    def children(self, node: ast.AST, nesting: int, depth: int) -> None:
        for child in ast.iter_child_nodes(node):
            self.visit(child, nesting, depth)

    def visit(self, node: ast.AST, nesting: int, depth: int) -> None:   # noqa: C901 - one case per node type
        if isinstance(node, (*_DEFS, ast.ClassDef)):
            return
        if isinstance(node, ast.If):
            self.branch(nesting)
            self.visit(node.test, nesting, depth)
            self.block(node.body, nesting + 1, depth + 1)
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):   # elif
                self.visit(node.orelse[0], nesting + 1, depth)
            else:
                self.block(node.orelse, nesting + 1, depth + 1)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            self.branch(nesting)
            for part in ("target", "iter", "test"):
                if getattr(node, part, None) is not None:
                    self.visit(getattr(node, part), nesting, depth)
            self.block(node.body, nesting + 1, depth + 1)
            self.block(node.orelse, nesting + 1, depth + 1)
        elif isinstance(node, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            node = cast(ast.Try, node)           # TryStar (3.11+) has the same fields
            self.block(node.body, nesting, depth + 1)
            for handler in node.handlers:
                self.branch(nesting)
                if handler.type is not None:
                    self.visit(handler.type, nesting, depth)
                self.block(handler.body, nesting + 1, depth + 1)
            self.block(node.orelse, nesting, depth + 1)
            self.block(node.finalbody, nesting, depth + 1)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                self.visit(item, nesting, depth)
            self.block(node.body, nesting, depth + 1)
        elif isinstance(node, ast.Match):
            self.visit(node.subject, nesting, depth)
            for i, case in enumerate(node.cases):
                if not _is_wildcard(case, i == len(node.cases) - 1):
                    self.branch(nesting)
                if case.guard is not None:
                    self.visit(case.guard, nesting + 1, depth)
                self.block(case.body, nesting + 1, depth + 1)
        elif isinstance(node, ast.IfExp):
            self.branch(nesting)
            self.children(node, nesting + 1, depth)
        elif isinstance(node, ast.BoolOp):
            extra = len(node.values) - 1
            self.cc += extra
            self.cognitive += extra
            self.children(node, nesting, depth)
        elif isinstance(node, ast.comprehension):
            for cond in node.ifs:
                self.branch(nesting)
            self.children(node, nesting, depth)
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            for _extra_for in node.generators[1:]:
                self.branch(nesting)
            self.children(node, nesting, depth)
        elif isinstance(node, ast.Return):
            self.returns += 1
            self.children(node, nesting, depth)
        else:
            self.children(node, nesting, depth)


_NOT_MAGIC = {0, 1, 2}
_SKIP_TOKENS = {tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT,
                tokenize.ENDMARKER, getattr(tokenize, "FSTRING_MIDDLE", -1), getattr(tokenize, "FSTRING_END", -1)}
_OPERAND_TOKENS = {tokenize.NUMBER, tokenize.STRING, getattr(tokenize, "FSTRING_START", -1)}


def _body_nodes(func) -> list[ast.AST]:
    """Every node in a function's body, outside nested defs and classes, in source order."""
    out: list[ast.AST] = []

    def walk(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (*_DEFS, ast.ClassDef)):
                continue
            out.append(child)
            walk(child)

    for stmt in func.body:
        if not isinstance(stmt, (*_DEFS, ast.ClassDef)):
            out.append(stmt)
            walk(stmt)
    return sorted(out, key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))


def _call_name(func: ast.AST) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts = [func.attr]
        value = func.value
        while isinstance(value, ast.Attribute):
            parts.append(value.attr)
            value = value.value
        if isinstance(value, ast.Name) and value.id not in ("self", "cls"):
            parts.append(value.id)
            return ".".join(reversed(parts))
        return func.attr
    return None


def _calls_and_magic(nodes: list[ast.AST]) -> tuple[list[str], list[str], int]:
    callees: dict[str, None] = {}
    in_range: set[int] = set()
    magic: list[str] = []
    asserts = 0
    for node in nodes:
        if isinstance(node, ast.Call):
            name = _call_name(node.func)
            if name:
                callees.setdefault(name, None)
            if name == "range":
                in_range.update(id(a) for a in node.args)
        elif isinstance(node, ast.Assert):
            asserts += 1
        elif (isinstance(node, ast.Constant) and type(node.value) in (int, float)
              and node.value not in _NOT_MAGIC and id(node) not in in_range):
            magic.append(repr(node.value))
    return list(callees), magic, asserts


def _nested_lines(func) -> int:
    """Lines of a function taken by the functions and classes defined inside it (decorators too):
    they are counted as their own functions, not again in their parent."""
    candidates = [*func.body, *(c for n in _body_nodes(func) for c in ast.iter_child_nodes(n))]
    lines: set[int] = set()
    for child in candidates:
        if isinstance(child, (*_DEFS, ast.ClassDef)):
            first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
            lines.update(range(first, (child.end_lineno or child.lineno) + 1))
    return len(lines)


def _skip_ranges(func) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Source ranges inside a function that are not its own code: the docstring and nested defs."""
    ranges = []
    for i, stmt in enumerate(func.body):
        is_doc = i == 0 and isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) \
            and isinstance(stmt.value.value, str)
        if is_doc or isinstance(stmt, (*_DEFS, ast.ClassDef)):
            ranges.append(((stmt.lineno, stmt.col_offset), (stmt.end_lineno, stmt.end_col_offset)))
    for node in _body_nodes(func):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (*_DEFS, ast.ClassDef)):
                ranges.append(((child.lineno, child.col_offset), (child.end_lineno, child.end_col_offset)))
    return ranges


def _halstead(func, tokens: list[tokenize.TokenInfo], starts: list[tuple[int, int]]) -> dict:
    """Operators and operands of the function's own body. ``starts`` is each token's start, in
    order, so only the function's own slice of the file's tokens is read."""
    start = (func.body[0].lineno, func.body[0].col_offset)
    end = (func.end_lineno, func.end_col_offset)
    skip = _skip_ranges(func)
    operators: Counter = Counter()
    operands: Counter = Counter()
    lo, hi = bisect.bisect_left(starts, start), bisect.bisect_right(starts, end)
    for tok in tokens[lo:hi]:
        if tok.start < start or tok.end > end or tok.type in _SKIP_TOKENS:
            continue
        if any(a <= tok.start and tok.end <= b for a, b in skip):
            continue
        if tok.type == tokenize.OP or (tok.type == tokenize.NAME and keyword.iskeyword(tok.string)):
            operators[tok.string] += 1
        elif tok.type == tokenize.NAME or tok.type in _OPERAND_TOKENS:
            operands[tok.string] += 1
    return halstead(operators, operands)


def _parameter_count(node: ast.FunctionDef | ast.AsyncFunctionDef, is_method: bool) -> int:
    a = node.args
    positional = [*a.posonlyargs, *a.args]
    count = len(positional) + len(a.kwonlyargs) + (a.vararg is not None) + (a.kwarg is not None)
    if is_method and positional and positional[0].arg in ("self", "cls"):
        count -= 1
    return count


def _is_public(name: str, private_scope: bool) -> bool:
    if private_scope:
        return False
    if name == "__init__":
        return True
    return not name.startswith("_")


class _Collector:
    def __init__(self, path: Path, tokens: list[tokenize.TokenInfo]):
        self.path = path
        self.tokens = tokens
        self.starts = [t.start for t in tokens]
        self.functions: list[FunctionMetrics] = []

    def scan(self, node: ast.AST, prefix: str, in_class: bool, private_scope: bool) -> None:
        """Find defs and classes below `node` (through any compound statement), in source order."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _DEFS):
                self.function(child, prefix, in_class, private_scope)
            elif isinstance(child, ast.ClassDef):
                self.scan(child, f"{prefix}{child.name}.", True, private_scope or child.name.startswith("_"))
            else:
                self.scan(child, prefix, in_class, private_scope)

    def function(self, node, prefix: str, in_class: bool, private_scope: bool) -> None:
        qualname = f"{prefix}{node.name}"
        scorer = _Scorer()
        scorer.block(node.body, 0, 1)
        doc = ast.get_docstring(node, clean=False)
        doc_node = node.body[0] if doc is not None else None
        end = node.end_lineno or node.lineno
        loc = end - node.lineno + 1 - _nested_lines(node)
        h = _halstead(node, self.tokens, self.starts)
        callees, magic, asserts = _calls_and_magic(_body_nodes(node))
        self.functions.append(FunctionMetrics(
            name=qualname,
            file=self.path,
            line=node.lineno,
            end_line=end,
            loc=loc,
            halstead_vocabulary=h["vocabulary"],
            halstead_length=h["length"],
            halstead_volume=h["volume"],
            halstead_difficulty=h["difficulty"],
            halstead_effort=h["effort"],
            halstead_bugs=h["bugs"],
            mi_woc=maintainability_index(h["volume"], scorer.cc, loc),
            magic_numbers=magic,
            magic_number_count=len(magic),
            magic_number_density=len(magic) / max(loc, 1),
            assert_count=asserts,
            assert_density=asserts / max(loc, 1),
            callees=callees,
            fan_out=len(callees),
            cyclomatic_complexity=scorer.cc,
            cognitive_complexity=scorer.cognitive,
            block_depth=scorer.max_depth,
            parameter_count=_parameter_count(node, in_class),
            return_path_count=scorer.returns,
            language="python",
            documented=doc is not None,
            doc_lines=(doc_node.end_lineno - doc_node.lineno + 1) if doc_node is not None else 0,
            is_public=_is_public(node.name, private_scope),
        ))
        # functions nested in a function are local, so never public
        self.scan(node, f"{qualname}.<locals>.", False, True)


def _imports(tree: ast.Module) -> list[str]:
    found: list[tuple[int, int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(node.lineno, node.col_offset, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            for alias in node.names:
                if alias.name == "*":
                    name = base
                elif node.module:
                    name = f"{base}.{alias.name}"
                else:
                    name = f"{base}{alias.name}"
                found.append((node.lineno, node.col_offset, name))
    seen: dict[str, None] = {}
    for _line, _col, name in sorted(found):
        seen.setdefault(name, None)
    return list(seen)


def walk_python_file(path: Path) -> PyFileResult:
    """Metrics for every function in a Python file. Raises SyntaxError (or UnicodeDecodeError)
    when the file cannot be read as Python."""
    path = Path(path)
    with tokenize.open(path) as f:       # honours a coding cookie and a UTF-8 BOM
        source = f.read()
    tree = ast.parse(source, filename=str(path))
    tokens = list(tokenize.generate_tokens(iter(source.splitlines(keepends=True)).__next__))
    collector = _Collector(path, tokens)
    collector.scan(tree, "", False, False)
    collector.functions.sort(key=lambda fm: (fm.line, fm.name))
    return PyFileResult(
        functions=collector.functions,
        imports=_imports(tree),
        module_documented=ast.get_docstring(tree) is not None,
    )
