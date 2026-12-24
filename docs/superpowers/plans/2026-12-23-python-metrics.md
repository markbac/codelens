# Python input and metrics (PR 1 of #139) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Python-only or mixed C + Python repository runs `codelens analyze` / `report` and gets
per-function metrics, hotspots and documentation coverage, with no libclang needed when there is no C.

**Architecture:** Python files become translation units tagged `language="python"` in the existing
pipeline. `_parse_one` sends them to a new `ast`-based walker that returns the same 15-tuple as the
C walker, so workers, timeouts, the parse cache, scope and model assembly are shared. A `language`
field on translation units, modules and functions lets C-only features and C standards skip Python.

**Tech Stack:** Python 3.10+ standard library (`ast`, `tokenize`), click, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-23-python-support-design.md` (section "PR 1 design").

## Global Constraints

- No new runtime dependency in PR 1 (ruff and pylint come in PR 2).
- C results must not change: existing tests pass unchanged, C metric values, breach ids and fingerprints identical.
- A Python-only run must not import `clang` or print anything about libclang or a C compiler.
- `language` values are exactly `"c"` and `"python"`; the default everywhere is `"c"`.
- Python threshold defaults: `cyclomatic_complexity: 10`, `cognitive_complexity: 15`, `function_loc: 50`, `parameter_count: 5`, `block_depth: 4`, `return_path_count: 5`; others as for C.
- Python exclusions: `.venv`, `venv`, `env`, `.tox`, `.nox`, `build`, `dist`, `__pycache__`, `site-packages`, `*.egg-info`, `node_modules`, `.git`, plus `.gitignore`d paths and `scope.exclude`.
- `doc_coverage_min` threshold defaults to `0` (off).
- `.pyi` files are not scanned.

## Review Focus

1. A Python file with a `SyntaxError` (or not UTF-8): one parse error for that file, the run continues and other files are analysed.
2. A repository whose `source_dir` contains a `.venv` with thousands of site-packages files: none of them are scanned, and discovery stays fast (prune excluded directories while walking, do not `rglob` then filter).
3. Nested functions, methods in nested classes and `async def`: each appears once with a unique qualified name, and a nested function's complexity is not also counted in its parent.
4. A mixed repo where a C function and a Python function share a name (`init`): callers/callees and hotspots do not merge them.
5. Not in a git repository, or `git` missing: `.gitignore` handling is skipped silently, and the run still completes.

Each has a test in the task that owns the code (Tasks 2, 3, 3, 5, 2).

---

### Task 1: Language field, config and shared metric formulas

**Files:**
- Create: `codelens/metrics/formulas.py`
- Modify: `codelens/parser/ewp.py` (`TranslationUnit`), `codelens/model/project.py` (`ModuleMetrics`, `FunctionMetrics`), `codelens/config.py`, `codelens/parser/ast_walker.py` (use formulas), `codelens/config.schema.json` (regenerate with `codelens config-schema -o codelens/config.schema.json`)
- Test: `tests/test_python_config.py`

**Interfaces:**
- Produces:
  - `TranslationUnit.language: str = "c"`, `TranslationUnit.module_name: str | None = None`
  - `ModuleMetrics.language: str = "c"`, `ModuleMetrics.doc_coverage: float = 0.0`, `ModuleMetrics.public_functions: int = 0`, `ModuleMetrics.documented_functions: int = 0`, `ModuleMetrics.module_documented: bool = False`
  - `FunctionMetrics.language: str = "c"`, `FunctionMetrics.documented: bool = False`, `FunctionMetrics.doc_lines: int = 0`, `FunctionMetrics.is_public: bool = True`, `FunctionMetrics.end_line: int = 0`
  - `ProjectConfig.languages: list[str]` (empty = detect), `ProjectConfig.python_dir: Path | None`
  - `ThresholdConfig.doc_coverage_min: float = 0.0`; `CodeLensConfig.python_thresholds: ThresholdConfig` (C thresholds with `thresholds.python` overrides and the Python defaults applied)
  - `thresholds_for(config, language: str) -> ThresholdConfig` in `codelens/config.py`
  - `halstead(op_counts: Counter, opd_counts: Counter) -> dict` and `maintainability_index(volume: float, cc: int, loc: int) -> float` in `codelens/metrics/formulas.py` (moved from `ast_walker._compute_halstead` and the MI expression in `collect`, same keys and values)

- [ ] **Step 1: Write the failing tests** in `tests/test_python_config.py`:

```python
def test_python_only_config_needs_only_source_dir(tmp_path):
    cfg = write_config(tmp_path, "project:\n  source_dir: .\n  languages: [python]\n")
    assert cfg.project.languages == ["python"] and cfg.project.mode == "directory"

def test_python_threshold_defaults_and_overrides(tmp_path):
    cfg = write_config(tmp_path, "project:\n  source_dir: .\nthresholds:\n  cyclomatic_complexity: 20\n"
                                 "  python:\n    function_loc: 60\n")
    py, c = thresholds_for(cfg, "python"), thresholds_for(cfg, "c")
    assert (c.cyclomatic_complexity, py.cyclomatic_complexity) == (20, 10)
    assert (py.function_loc, py.cognitive_complexity, py.parameter_count, py.block_depth) == (60, 15, 5, 4)
    assert c.doc_coverage_min == 0.0

def test_unknown_language_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="project.languages"):
        write_config(tmp_path, "project:\n  source_dir: .\n  languages: [rust]\n")

def test_halstead_and_mi_formulas_match_known_values():
    h = halstead(Counter({"=": 2, "+": 1}), Counter({"a": 2, "b": 1, "1": 1}))
    assert h["vocabulary"] == 6 and h["length"] == 7 and round(h["volume"], 3) == round(7 * math.log2(6), 3)
    assert maintainability_index(0.0, 1, 1) == 100.0
```

(`write_config` writes `config.yaml` in `tmp_path` and returns `load_config(path)`.) A user value in
`thresholds.python` wins over the Python default; a user value at the top level of `thresholds`
applies to C only, and to Python only for keys that have no Python default.

- [ ] **Step 2: Run** `python -m pytest tests/test_python_config.py -v` — expected: FAIL (import errors).
- [ ] **Step 3: Implement** the fields, config parsing (`languages`, `python_dir`, `thresholds.python`, `doc_coverage_min`), `thresholds_for`, and `formulas.py`; switch `ast_walker` to call `halstead()` and `maintainability_index()`.
- [ ] **Step 4: Run** `python -m pytest tests/test_python_config.py tests/test_config*.py tests/test_ast_walker*.py -q` — expected: PASS. Regenerate the schema; `python -m pytest tests/test_config_schema*.py -q` PASS.
- [ ] **Step 5: Commit** `git commit -m "Python support: language field, project.languages, per-language thresholds"`

---

### Task 2: Python file discovery

**Files:**
- Create: `codelens/parser/pydiscover.py`
- Modify: `codelens/parser/pipeline.py` (`read_project`)
- Test: `tests/test_python_discovery.py`, fixtures `tests/fixtures/python_pkg/` (see Task 3) and `tests/fixtures/mixed_c_python/` (`src/drv.c`, `tools/gen.py`, `pyproject.toml`)

**Interfaces:**
- Consumes: `TranslationUnit.language`, `.module_name`, `ProjectConfig.languages`, `.python_dir` (Task 1)
- Produces:
  - `discover_python(config: CodeLensConfig) -> list[TranslationUnit]` — `.py` files under `config.project.python_dir or config.project.source_dir or config.project.proj_dir`, `language="python"`, `defines=[]`, `include_paths=[]`, `boundary_class` from the existing scope classification (`dirscan._classify_boundary`), `module_name` dotted.
  - `detect_languages(config: CodeLensConfig) -> list[str]` — the rule in the spec ("Config" section), used when `project.languages` is empty.
  - `read_project` appends `discover_python(config)` to `source_files` when `"python"` is in the languages; in directory mode with languages `["python"]`, it does not scan for `.c`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_finds_package_modules_with_dotted_names(): ...      # python_pkg: {"shapes", "shapes.geometry", "shapes.io.reader"} for a src/ layout read from pyproject.toml
def test_skips_virtualenvs_build_and_caches(tmp_path): ...    # .venv/lib/site-packages/x.py, build/y.py, __pycache__/z.py, pkg.egg-info/w.py, a.pyi all absent
def test_excluded_dirs_are_not_walked(tmp_path, monkeypatch): ...  # patch os.scandir/Path.iterdir counter: nothing under .venv is listed
def test_gitignored_paths_are_skipped_in_a_git_repo(tmp_path): ...  # git init, .gitignore "generated/", generated/g.py absent
def test_no_git_repo_or_no_git_binary_is_fine(tmp_path, monkeypatch): ...  # PATH without git: still returns files, no exception, no output
def test_scope_exclude_globs_apply(tmp_path): ...
def test_detect_languages(tmp_path): ...  # only .py -> ["python"]; .c only -> ["c"]; both -> ["c", "python"]; compile_commands config -> includes "c"
def test_mixed_repo_reads_c_and_python(): ...  # read_project on mixed_c_python: one .c TU (language "c") and one .py TU
```

- [ ] **Step 2: Run** `python -m pytest tests/test_python_discovery.py -v` — expected: FAIL.
- [ ] **Step 3: Implement** with `os.walk` and in-place pruning of `dirnames`; `.gitignore` via `git ls-files --others --ignored --exclude-standard --directory -z` run in the source root (skipped on any `OSError` / non-zero exit / timeout 30 s); module names from `pyproject.toml` (`tomllib`, or `tomli` < 3.11, absent = path-based).
- [ ] **Step 4: Run** the new tests and `tests/test_dirscan*.py` — PASS.
- [ ] **Step 5: Commit** `"Python support: discover .py files and detect project languages"`

---

### Task 3: Python walker — structure, complexity and documentation

**Files:**
- Create: `codelens/parser/py_walker.py`, `tests/fixtures/python_pkg/` (`pyproject.toml`, `src/shapes/__init__.py`, `src/shapes/geometry.py`, `src/shapes/io/reader.py`, `src/shapes/broken.py` with a syntax error)
- Test: `tests/test_py_walker.py`

**Interfaces:**
- Consumes: `FunctionMetrics` fields (Task 1).
- Produces: `walk_python_file(path: Path) -> PyFileResult` where
  `@dataclass PyFileResult: functions: list[FunctionMetrics]; imports: list[str]` (dotted module names imported); `module_documented: bool`; `diagnostics: list[dict]`.
  Raises `SyntaxError` for an unparseable file (Task 5 turns it into a parse error).

Rules (from the spec, "Python front end"): qualified names as `__qualname__` (`f`, `Class.method`,
`outer.<locals>.inner`); lambdas fold into the enclosing function; cyclomatic = 1 + `if`/`elif`,
`for`/`async for`, `while`, each `except` handler, each extra `and`/`or` operand, comprehension `if`
and extra `for` clauses, conditional expression, `match` case except a final `case _`; cognitive per
SonarSource (as `ast_walker`); block depth; parameters = posonly + args + kwonly + 1 for `*args` +
1 for `**kwargs`, minus `self`/`cls` for methods; return paths; `loc` = non-blank, non-comment lines
from `def` to the end of the body excluding the docstring; `end_line`; `documented` = has a docstring;
`doc_lines` = docstring line count; `is_public` = no leading `_` on the function or any enclosing
class, dunders other than `__init__` not public; `language="python"`.

- [ ] **Step 1: Write the failing tests** — the fixture's functions with expected values as a table:

```python
EXPECTED = {   # name: (cyclomatic, cognitive, block_depth, params, returns, documented, is_public)
    "area":                       (1, 0, 0, 1, 1, True,  True),
    "classify":                   (5, 7, 2, 2, 3, True,  True),   # if/elif/else, nested for+if, and-chain
    "Shape.__init__":             (1, 0, 0, 2, 1, True,  True),
    "Shape._scale":               (2, 1, 1, 1, 1, False, False),
    "Shape.__repr__":             (1, 0, 0, 0, 1, False, False),
    "parse.<locals>.convert":     (3, 2, 1, 1, 2, False, True),
    "parse":                      (2, 1, 1, 2, 1, True,  True),   # convert's branches not counted here
    "Reader.Inner.read_all":      (4, 4, 2, 1, 1, True,  True),   # async def, match with 3 cases + case _
}
def test_function_metrics_match_expected(): ...        # walk each fixture file; compare every EXPECTED row
def test_cyclomatic_matches_radon_definition(): ...     # assert the 'classify' and 'read_all' values with a comment giving radon's output
def test_lambdas_fold_into_parent_and_names_are_unique(): ...
def test_module_docstring_sets_module_documented(): ...
def test_syntax_error_raises(): ...                     # broken.py -> SyntaxError with lineno
```

Write the fixture so these values are true, and record the radon numbers (`radon cc -s`) in a comment once by hand; radon is not a test dependency.

- [ ] **Step 2: Run** `python -m pytest tests/test_py_walker.py -v` — expected: FAIL.
- [ ] **Step 3: Implement** an `ast.NodeVisitor` that keeps a qualname stack and starts a fresh counter per `FunctionDef`/`AsyncFunctionDef`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `"Python support: ast walker for structure, complexity and docstrings"`

---

### Task 4: Python walker — Halstead, magic numbers and calls

**Files:**
- Modify: `codelens/parser/py_walker.py`
- Test: `tests/test_py_walker.py`

**Interfaces:**
- Consumes: `halstead()`, `maintainability_index()` (Task 1).
- Produces: `FunctionMetrics` Halstead fields, `mi_woc`, `magic_numbers`, `magic_number_count`, `magic_number_density`, `assert_count`, `callees`, `fan_out` filled by `walk_python_file`.

Rules: Halstead operators = `tokenize` OP tokens and keywords (`keyword.kwlist`) in the body;
operands = NAME (non-keyword), NUMBER and STRING tokens (docstring excluded). Magic numbers = numeric
literals other than 0, 1, -1 and 2, ignoring default argument values, module-level `NAME = <number>`
and arguments of `range()`. Callees: `foo()` → `foo`, `self.bar()` / `cls.bar()` → `bar`,
`mod.baz()` → `mod.baz`; `fan_out` = distinct callees.

- [ ] **Step 1: Write the failing tests:**

```python
def test_halstead_counts_for_a_small_function(): ...  # `def f(a, b):\n    return a + b * 2`: body tokens only ->
    # operators {return, +, *} (n1=3, N1=3), operands {a, b, 2} (n2=3, N2=3): vocabulary 6, length 6, volume 6*log2(6)
def test_magic_numbers_ignore_defaults_constants_and_range(): ...  # function using 0, 1, 2, 7, 3.5, range(10), default x=42 -> ["7", "3.5"]
def test_callees_and_fan_out(): ...                    # foo(), self.bar(), os.path.join() -> ["foo", "bar", "os.path.join"], fan_out 3
```

- [ ] **Step 2: Run** — FAIL.  **Step 3: Implement.**  **Step 4: Run** `tests/test_py_walker.py` — PASS.
- [ ] **Step 5: Commit** `"Python support: Halstead, magic numbers and callees"`

---

### Task 5: Pipeline integration and no-libclang runs

**Files:**
- Modify: `codelens/parser/pipeline.py` (`_parse_one`, `run_pipeline` libclang resolution, cache context), `codelens/preflight.py` (`run_static_preflight`), `codelens/metrics/file_metrics.py` (Python line classification), `codelens/graph/engines.py` (name resolution by language)
- Test: `tests/test_python_pipeline.py`

**Interfaces:**
- Consumes: `walk_python_file` (Tasks 3–4), `discover_python` (Task 2).
- Produces:
  - `_parse_one` returns the standard 15-tuple for a TU dict with `"language": "python"` (tu_dicts gain `language` and `module_name` keys): functions, no globals, `includes` = imported project files resolved via `module_name`, and the `SyntaxError` as an error string `"SyntaxError: <msg> (line N)"` classified as `parse-error`.
  - Module assembly sets `ModuleMetrics.language` and `module_documented` from the TU (carry `module_documented` in the diagnostics slot as `{"severity": "info", "kind": "module_documented"}`, or add a field to the tuple — the builder's choice, but the cache key must include it).
  - libclang is located only if any in-scope TU has `language == "c"`; `run_static_preflight` checks libclang only when C is among the languages.
  - `_classify_lines(text, language="c")` gains `language` (`"python"`: `#` comments; docstrings count as comment lines); `complexity_trend` passes the language from the file suffix (`.py` → python) when it re-reads historical versions.
  - The call graph resolves callees only within the same language.

- [ ] **Step 1: Write the failing tests:**

```python
def test_python_only_run_needs_no_libclang(tmp_path, monkeypatch, capsys): ...
    # copy python_pkg, config languages [python]; monkeypatch locate_libclang and ast_walker._ensure_clang to raise;
    # run_pipeline succeeds; captured output contains no "libclang" and no "compiler"; model has the EXPECTED functions
def test_syntax_error_file_is_one_parse_error(tmp_path): ...   # broken.py -> parse_stats["failed"] == 1, others parsed
def test_non_utf8_python_file_is_a_parse_error(tmp_path): ...
def test_mixed_repo_has_both_languages_and_c_is_unchanged(): ...  # mixed_c_python: drv.c functions identical to a C-only run of the same file; gen.py functions language "python"
def test_same_function_name_in_c_and_python_is_not_merged(): ...   # init in drv.c and gen.py: callers/fan_in computed separately
def test_python_file_line_counts(): ...                            # file_sloc / file_comment_lines for geometry.py
def test_complexity_trend_classifies_old_python_versions(): ...   # a committed .py history: '#' lines counted as comments
```

- [ ] **Step 2: Run** `python -m pytest tests/test_python_pipeline.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new tests and the existing pipeline tests: `python -m pytest tests/test_pipeline*.py tests/test_parse*.py tests/test_python_pipeline.py -q` — PASS.
- [ ] **Step 5: Commit** `"Python support: parse Python files in the pipeline without libclang"`

---

### Task 6: Breaches, documentation coverage and C Doxygen detection

**Files:**
- Modify: `codelens/baseline.py` (`compute_breaches`, `compute_breaches_from_json`), `codelens/metrics/aggregates.py`, `codelens/parser/ast_walker.py` (C `documented`, `is_public`, `module_documented`), `codelens/output/exports.py`, `codelens/output/console.py`, `codelens/output/templates/report.html.j2`
- Test: `tests/test_doc_coverage.py`, fixture `tests/fixtures/doc_c/` (`doc.c`, `doc.h`)

**Interfaces:**
- Consumes: `thresholds_for` (Task 1); documentation fields (Tasks 1, 3).
- Produces:
  - Breaches use `thresholds_for(config, f.language)` per function. `main_sequence_distance` module breaches only for `language == "c"` modules.
  - New module metric `doc_coverage` (in `_MODULE_METRICS`-style check, but a *minimum*): breach when `doc_coverage_min > 0` and `public_functions > 0` and `doc_coverage < doc_coverage_min`; metric key `doc_coverage`, `value` = coverage, `threshold` = minimum.
  - `aggregate_module_metrics` fills `public_functions`, `documented_functions`, `doc_coverage` (1.0 when no public functions).
  - `model.doc_summary: dict` = `{"overall": float, "by_language": {lang: {"public": int, "documented": int, "coverage": float, "modules_documented": int, "modules": int}}}`, written to the JSON export under `documentation`, printed as one console line per language, shown in the HTML report's summary.
  - C: `documented` when `cursor.raw_comment` (any redeclaration) starts with `/**`, `/*!`, `///` or `//!`; `is_public` = not `static`; `module_documented` when the file's first comment block is Doxygen and contains `@file` or `\file`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_python_functions_use_python_thresholds(): ...  # a Python function with cyclomatic 12 breaches (limit 10); a C function with 12 does not (limit 15)
def test_doc_coverage_counts_public_functions_only(): ...  # python_pkg geometry.py: public 4, documented 3 -> 0.75
def test_doc_coverage_breach_only_when_minimum_set(): ...   # min 0 -> no breach; min 0.8 -> one module breach, metric "doc_coverage", value 0.75, threshold 0.8
def test_c_doxygen_comments_count_plain_comments_do_not(): ...  # doc.c: /** */ yes, /// yes, /*! */ yes, /* */ no, static fn not public, documented only in doc.h yes
def test_c_file_header_sets_module_documented(): ...
def test_doc_summary_in_json_export(): ...
def test_existing_c_breaches_unchanged(): ...               # run the existing C breach fixture: same ids and values as before (compare to a stored list)
```

- [ ] **Step 2: Run** `python -m pytest tests/test_doc_coverage.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new tests plus `tests/test_baseline*.py tests/test_identity.py tests/test_html*.py -q` — PASS.
- [ ] **Step 5: Commit** `"Documentation coverage for Python docstrings and C Doxygen comments; per-language thresholds"`

---

### Task 7: C-only features off for Python, doctor and init

**Files:**
- Modify: `codelens/standards/__init__.py` (`_native_hits`), `codelens/standards/sourcechecks.py` (`analysed_modules`, `first_party_files`), `codelens/standards/engines.py` (`run_callgraph_engine`), `codelens/rtos_analysis.py`, `codelens/state_machines.py`, `codelens/footprint.py`, `codelens/header_checks.py`, `codelens/cbom.py` (C API catalogue only on C files), `codelens/cli/commands.py` (`doctor`, `init`, `dump-ast`, `debug-parse`, `--auto-stub`), `codelens/output/html_report.py` (hide C-only sections with no C modules)
- Test: `tests/test_python_c_only_off.py`

**Interfaces:**
- Consumes: `language` fields (Task 1), pipeline (Task 5).
- Produces: every standard whose `Standard.language == "c"` sees only C modules/TUs/functions (`analysed_modules(model, config, language="c")`, `first_party_files(..., language="c")`). `codelens init --type python` writes a Python starter config (`project.source_dir: .`, `project.languages: [python]`, `thresholds.python` block commented); `--type auto` picks `python` when the folder has `pyproject.toml`/`setup.py` and no C build input. `doctor` skips libclang and compiler checks when the config's languages are `["python"]` and says "Python only: libclang and C compiler checks skipped". `dump-ast` / `debug-parse` on a Python file exit 2 with "only for C and C++ files".

- [ ] **Step 1: Write the failing tests:**

```python
def test_c_standards_never_report_python_files(tmp_path): ...   # mixed fixture, enable codelens and codelens-cstd: no finding file ends with .py
def test_python_only_report_has_no_c_sections(tmp_path): ...    # HTML has no RTOS, footprint, header checks or state machine sections; no warnings printed
def test_doctor_python_only_skips_libclang(tmp_path): ...
def test_init_python_template(tmp_path, monkeypatch): ...       # pyproject.toml only -> --type auto writes languages: [python]; loading it works
def test_debug_parse_refuses_python_file(tmp_path): ...
```

- [ ] **Step 2: Run** — FAIL.  **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite in the background: `python -m pytest -q -p no:cacheprovider` — expected: only `tests/test_arch_drift.py::test_diff_against_a_git_revision` fails (fails on `main` too).
- [ ] **Step 5: Commit** `"Python support: keep C-only features and standards off Python files; doctor and init"`

---

### Task 8: Docs

**Files:**
- Modify: `README.md` (key features, quick start line), `docs/guide/getting-started.md` (Python-only config), `docs/guide/reference.md` (`project.languages`, `project.python_dir`, `thresholds.python`, `doc_coverage_min`, documentation coverage), `config.example.yaml`
- Test: `tests/test_docs.py` (existing)

- [ ] **Step 1:** Document each new key with its default, the Python threshold defaults, the exclusion list and what counts as documented in each language (from the spec, "Documentation coverage"). Say that ruff/pylint findings and Python standards come later.
- [ ] **Step 2: Run** `python -m pytest tests/test_docs.py -q` and `python -m ruff check .` — PASS.
- [ ] **Step 3: Commit** `"Docs: Python input, thresholds and documentation coverage"`
