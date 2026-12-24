# Python support: design (parent #139)

## Intent

CodeLens analyses Python as well as C and C++: the same metrics, hotspots, baselines, PR check,
SARIF and HTML report, plus Python coding standards. It is for running CodeLens on the owner's
own Python projects (reqtool, Wattson, taskboard and others) and on CodeLens itself. Metrics come
first, then ruff/pylint findings in PRs.

The owner also wants documentation checked: Python code should have docstrings, and C code
should have Doxygen-style comments.

## Goals

- A Python-only repository runs `codelens analyze` / `report` with no libclang, compiler or build
  description installed, and produces the same per-function metrics, hotspots, trend and history
  as for C.
- Mixed C + Python repositories run in one pass and one model.
- Documentation coverage is measured for both languages: Python docstrings, C Doxygen comments.
- Later PRs: ruff (core) and pylint (`codelens[python]` extra, run as a subprocess and never
  imported) findings, Python standards (PEP 8, PEP 257, PEP 484, security), identity and outputs.

## Non-goals

- Python architecture recovery (import graph, layers). A possible follow-up.
- MISRA, CERT and the other C standards, RTOS analysis, footprint, header checks and auto-stubbing
  on Python files.
- Type inference or call resolution across modules beyond what `ast` gives directly.

## Anti-goals

- A Python-only run that warns about missing libclang, or shows empty C sections in the report.
- Changing any C result: existing baselines, ids and metrics for C files stay byte-identical.
- Importing pylint (GPL-2) into the CodeLens process.

## Approaches considered

1. **Python files as extra translation units in the existing pipeline** (picked). Discovery adds
   `.py` files tagged `language: python`; `_parse_one` sends them to a new `ast` front end that
   returns the same result tuple as the C walker. Parallel workers, timeouts, the parse cache,
   scope classification and model assembly are reused unchanged, and mixed repositories work for free.
2. **A separate Python pipeline merged into the model afterwards.** Cleaner separation, but
   duplicates caching, timeouts, scope and assembly, and needs merge rules for mixed repos.
3. **Wrap radon or lizard for metrics.** Fast to start, but adds a dependency whose definitions
   differ from CodeLens's C metrics, and lizard's cognitive complexity is not there.

ruff and pylint (PR 2) run as built-in importers in the existing standards import path
(`standards/importers.py`), with Python standards as YAML using `tool_map`, rather than a new
findings mechanism.

## Delivery

| PR | Issues | Result |
|---|---|---|
| 1 | #141, #142, #146 + documentation coverage | Python input and metrics; Python-only runs need no libclang |
| 2 | #143, #144 | ruff and pylint findings |
| 3 | #145 | Python standards, hidden findings from `# noqa` / `# pylint: disable` |
| 4 | #147, #148 | identity, outputs, docs, dogfooding |

#140 (SARIF baselineState for pr_pull) is not Python-specific and is handled separately.

## PR 1 design

### Config (`project.languages`)

- `project.languages`: list of `c`, `python`. Default: detect. Detection: `python` when
  `source_dir` (or the project root) contains `.py` files after exclusions; `c` when the project
  has a C build input (ewp, compile_commands, keil, cproject) or `.c` files in directory mode.
- A Python-only config needs only `project.source_dir` (mode `directory`); `ewp` and the other
  build inputs are not required.
- In a mixed repository, C/C++ comes from the build input as today, and Python from a scan of
  `source_dir` (or `project.python_dir` if set).
- Exclusions for Python: `.venv`, `venv`, `env`, `.tox`, `.nox`, `build`, `dist`, `__pycache__`,
  `site-packages`, `*.egg-info`, `node_modules`, `.git`; paths ignored by `.gitignore` (via
  `git ls-files --others --ignored --exclude-standard --directory` when in a git repo, otherwise
  skipped); plus `scope.exclude` globs.
- `pyproject.toml`: read `[project].name` and source roots (`[tool.setuptools.packages.find].where`,
  `[tool.setuptools] package-dir`, or a `src/` layout) to compute module names. Without it, module
  names come from the path relative to `source_dir`.
- `config.schema.json` and the guide updated.

### Python front end (`codelens/parser/py_walker.py`)

Uses `ast` only. One result per file in the same tuple shape as the C walker, so assembly is shared.
Per function (`FunctionMetrics`):

- **name**: qualified within the module: `func`, `Class.method`, `outer.<locals>.inner`, as
  `__qualname__` would give. Lambdas are not separate functions; their complexity counts toward
  the enclosing function.
- **cyclomatic complexity**: 1 + each `if`/`elif`, `for`/`async for`, `while`, `except` handler,
  each `and`/`or` operand beyond the first, comprehension `if` and extra `for` clauses,
  conditional expression and `match` case (not a final wildcard `case _`). `with` and `assert` do
  not count. Close to radon's definition; tests spot-check against radon values.
- **cognitive complexity**: SonarSource rules, as the C walker applies them (nesting increments for
  `if`, loops, `except`, `match`, conditional expressions; +1 per sequence of like boolean operators;
  recursion +1).
- **loc / function length**: lines from `def` to the end of the body, excluding blank and
  comment-only lines, as for C.
- **block depth**: deepest nesting of compound statements inside the body.
- **parameter count**: positional-only, positional, keyword-only, plus 1 each for `*args` and
  `**kwargs`; `self`/`cls` on methods not counted.
- **return path count**: `return` statements (plus one for falling off the end when reachable).
- **Halstead**: operators and operands from the token stream (`tokenize`) of the body, same formulas
  as C.
- **magic numbers**: numeric literals other than 0, 1, -1, 2 and those in default arguments,
  constant assignments at module level (`NAME = 10`) and `range()`; density as for C.
- **assert count**, **callees** (names called directly: `foo()`, `self.bar()` as `bar`,
  `mod.baz()` as `mod.baz`), **fan out**.
- Fields with no Python meaning (ISR, globals volatility, RTOS calls, state machines, stack
  estimate, dispatch tables) stay at their defaults.

Per module: `loc`, comment lines (`#` lines, docstrings counted as documentation not code),
function count, `imports` as include edges to files in the project (resolved through module names).

A file that does not parse (`SyntaxError`) is a parse error with file and line, exactly like a
C parse failure (counted, shown in parse health, `--fail-on-parse-error` applies).

### Documentation coverage (both languages)

New fields:

- `FunctionMetrics.documented: bool` and `FunctionMetrics.doc_lines: int`.
- `ModuleMetrics.doc_coverage: float` (documented public functions / public functions) and
  `ModuleMetrics.module_documented: bool` (file header / module docstring).
- Project summary: documentation coverage overall and per language, in the console summary, JSON
  export and HTML report.

Python: `documented` when the function has a docstring (`ast.get_docstring`). Public means the
name (and each enclosing class) does not start with `_`; dunder methods other than `__init__` are
not counted. `module_documented` when the module has a docstring.

C: `documented` when the function has a Doxygen-style comment: `/** ... */`, `/*! ... */` or
`///` / `//!` lines immediately before the definition or before a declaration of it (libclang's
`cursor.raw_comment` attaches these comments and looks at earlier declarations, including in
headers). Ordinary `/* */` comments do not count. Public means not `static`.
`module_documented` when the file starts with a Doxygen `@file` (or `\file`) block.

Gating: a new threshold `doc_coverage_min` (default off, `0`) raises a module-level breach when a
module's coverage is below it. Detailed checks stay where they are: `codelens-cstd` already checks
Doxygen tags (`doc-comment`, `doc-tags`, `file-header`), and ruff's `D` rules (PEP 257) come in
PR 2/3.

### Thresholds per language

`thresholds.python:` overrides the defaults for Python functions. Python defaults: cyclomatic 10,
cognitive 15, function_loc 50, parameter_count 5, block_depth 4, return_path_count 5, other
values as for C. Breaches use the language's thresholds; the metric names are the same.

### C-only features off for Python (#146)

- libclang is resolved only when C files are in scope. A Python-only run never imports `clang`.
- The C standards (MISRA, CERT, BARR-C, AUTOSAR, TS 17961, Power of 10, `codelens`, `codelens-cstd`,
  `codelens-hides`) only run on C files (their standards carry `language: c`).
- RTOS analysis, state machines, linker map footprint and growth limits, header checks,
  auto-stubbing, CBOM C API catalogues, `dump-ast` and `debug-parse` skip Python files; with no C
  files they are skipped without messages and their report sections are hidden.
- `codelens doctor` skips libclang and compiler checks when no C is analysed (ruff/pylint checks
  arrive in PR 2). `codelens init` offers a Python starter config.
- Hotspots, complexity trend, tech debt and run history include Python files with no change.

### Tests

- Python-only fixture package with known metric values per function (spot-checked against radon
  for cyclomatic complexity) and known documentation coverage.
- Mixed C + Python fixture: both languages in one model; C results unchanged.
- A Python-only run with libclang made unavailable completes with no libclang message.
- C documentation coverage on a fixture with `/** */`, `///`, plain `/* */` and header-only
  Doxygen comments.
- Parse error handling for a file with a `SyntaxError`.

## Left to the builder

- Exact data structure for language tagging on translation units.
- How the report shows the language (column or filter) in PR 1; the full language filter is PR 4.
- Whether `.pyi` stubs are scanned (suggested: no).
