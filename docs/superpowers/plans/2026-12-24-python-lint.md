# Python lint findings (PR 2 of #139) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CodeLens runs ruff and pylint on the Python files it analyses and reports their findings as ordinary rule findings (gate, baselines, deviations, PR check, SARIF, report).

**Architecture:** A new `codelens/lint/` package runs each tool once per analysis as a subprocess with JSON output, maps each message to a generated `Rule` in a built-in `ruff` or `pylint` standard, de-duplicates the two, and caches the result. `compute_breaches` adds the findings; when standards are enabled they go through `run_standards` instead, so deviations and triage apply.

**Tech Stack:** Python 3.10+, ruff (core dependency, run as `python -m ruff`), pylint (`codelens[python]` extra, run as `python -m pylint`, never imported), pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-python-lint-design.md` (parent: `2026-12-23-python-support-design.md`).

## Global Constraints

- pylint is never imported by CodeLens: availability is checked with `importlib.util.find_spec("pylint")`, and it runs only as `[sys.executable, "-m", "pylint", ...]`.
- `ruff>=0.5` becomes a core dependency; `pylint>=3.0` is the `python` extra (`pip install codelens[python]`).
- A run with no Python modules never starts a linter, and its findings, ids and output are unchanged.
- Default rules when the project has no config of its own: ruff `F,E9,B,S,D` with `pydocstyle.convention = "pep257"`; pylint `--disable=C,R,I` (errors and warnings).
- Rule keys: `ruff:<code>` (`ruff:B006`), `pylint:<message id>` (`pylint:W0612`).
- Severity: pylint fatal/error high, warning medium, refactor/convention low, info dropped; ruff `F`, `E9`, `S` high, `B` medium, everything else low.
- Category: high → `required`, medium and low → `advisory`. Rule severity for SARIF: high `error`, medium `warning`, low `note`.
- A missing or failing tool prints one line and skips that tool; it never fails the run.
- Config section and defaults: `python: {ruff: {enabled: true, rules: auto}, pylint: {enabled: true, rules: auto, jobs: 0}, prefer: ruff}`; `rules` is `auto`, `project` or `codelens`.

## Review Focus

1. Several hundred Python files on Windows: the command line must stay under the ~32k character limit, so files go to each tool in chunks (at most 150 per call), with the same results as one call.
2. A tool that is installed but crashes, prints no JSON or exits with a usage error: one line naming the tool and the tail of its stderr; other tool and the run continue.
3. A project whose own ruff config excludes a folder: those files are not reported even though CodeLens passes them explicitly (`--force-exclude`).
4. Paths with spaces, non-ASCII names or different letter case on Windows: every finding maps back to the model's file (compare resolved, case-normalised paths); one that maps to no analysed file is dropped.
5. The same tree analysed twice: identical breach ids, the second time from the cache with no linter subprocess.

Each has a test in the task that owns the code (Tasks 3, 3, 3, 3, 4).

---

### Task 1: Config and dependencies

**Files:**
- Modify: `codelens/config.py`, `codelens/config.schema.json` (regenerate), `pyproject.toml`, `.github/workflows/ci.yml` (install `.[dev,python]` in the Tests job)
- Test: `tests/test_python_lint_config.py`

**Interfaces:**
- Produces: `LinterConfig(enabled: bool = True, rules: str = "auto", jobs: int = 0)`, `PythonLintConfig(ruff: LinterConfig, pylint: LinterConfig, prefer: str = "ruff")`, `CodeLensConfig.python: PythonLintConfig`. `LINT_RULE_MODES = ("auto", "project", "codelens")`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_defaults(): ...                       # no python: section -> ruff and pylint enabled, rules "auto", jobs 0, prefer "ruff"
def test_section_is_read(): ...                # python: {ruff: {rules: codelens}, pylint: {enabled: false, jobs: 2}, prefer: pylint}
def test_bad_rules_value_is_a_config_error(): ...  # rules: strict -> ConfigError mentioning "python.ruff.rules"
def test_bad_prefer_is_a_config_error(): ...   # prefer: flake8 -> ConfigError mentioning "python.prefer"
def test_dependencies(): ...                   # pyproject: "ruff" in core dependencies; optional-dependencies["python"] has pylint
```

- [ ] **Step 2: Run** `python -m pytest tests/test_python_lint_config.py -q` — FAIL.
- [ ] **Step 3: Implement** the dataclasses and parsing next to `ProjectConfig` handling; regenerate the schema with `python -m codelens config-schema --output codelens/config.schema.json`.
- [ ] **Step 4: Run** the new tests plus `tests/test_python_config.py tests/test_config*.py -q` — PASS.
- [ ] **Step 5: Commit** `"Python lint: config section, ruff core dependency, pylint extra"`

---

### Task 2: Mapping tool messages to rules

**Files:**
- Create: `codelens/lint/__init__.py` (empty for now), `codelens/lint/rules.py`
- Test: `tests/test_lint_rules.py`

**Interfaces:**
- Produces:
  - `LintFinding(tool: str, code: str, name: str, message: str, file: Path, line: int, kind: str)` (dataclass, frozen). `kind`: pylint's message type (`error`, `warning`, ...); for ruff `""`.
  - `severity_of(f: LintFinding) -> str | None` — `"high" | "medium" | "low"`, or `None` to drop.
  - `cwe_of(f: LintFinding) -> list[str]` — ruff `S` codes only, e.g. `["CWE-95"]`.
  - `rule_for(f: LintFinding) -> Rule` — `Rule(standard=f.tool, id=f.code, kind="rule", title=f.name, category=..., decidable=True, scope="file", check_type="import", cwe=..., severity=...)`.
  - `lint_standard(tool: str, rules: list[Rule]) -> Standard` — `Standard(id=tool, name="ruff" | "pylint", revision=<tool version or "">, categories=["required", "advisory"], rules={r.id: r})`.
  - `deduplicate(findings: list[LintFinding], prefer: str) -> list[LintFinding]`.
  - `DUPLICATES: dict[str, str]` ruff code → pylint id, at least `F401:W0611, F841:W0612, B006:W0102, E999:E0001, F821:E0602, S307:W0123, F811:E0102, B018:W0104, F632:R0123`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_pylint_severity(): ...      # fatal/error high, warning medium, refactor low, convention low, info None
def test_ruff_severity(): ...        # F401 high, E999 high, S307 high, B006 medium, D100 low, E501 low
def test_security_cwe(): ...         # S307 -> ["CWE-95"], S602 -> ["CWE-78"], S301 -> ["CWE-502"], S105 -> ["CWE-259"], B006 -> []
def test_rule_for(): ...             # key "ruff:B006", category "advisory", severity "warning"; F401: category "required", severity "error"; D100: severity "note"
def test_deduplicate_prefers_ruff(): ...     # F841 + W0612 same file/line -> only the ruff one; different line -> both kept
def test_deduplicate_prefers_pylint(): ...   # prefer="pylint" keeps W0612
```

- [ ] **Step 2: Run** `python -m pytest tests/test_lint_rules.py -q` — FAIL.
- [ ] **Step 3: Implement** in `codelens/lint/rules.py`. The `S`→CWE table covers at least S101 (CWE-703), S102/S307 (CWE-95), S103 (CWE-732), S104 (CWE-605), S105–S107 (CWE-259), S108 (CWE-377), S110 (CWE-703), S113 (CWE-400), S301–S302 (CWE-502), S303–S305/S324 (CWE-327), S311 (CWE-330), S320 (CWE-611), S501 (CWE-295), S506 (CWE-502), S602–S607 (CWE-78), S608 (CWE-89), S701 (CWE-79).
- [ ] **Step 4: Run** the same — PASS.
- [ ] **Step 5: Commit** `"Python lint: map ruff and pylint messages to rules, severity, CWE and duplicates"`

---

### Task 3: Running ruff and pylint

**Files:**
- Create: `codelens/lint/tools.py`
- Create fixture: `tests/fixtures/python_lint/` — `pkg/__init__.py`, `pkg/bad.py` (unused import `os`, unused variable, mutable default, `eval`, a missing docstring, one long line), `pkg/clean.py` (no findings under the default rules), `my dir/naïve.py` (one unused import).
- Test: `tests/test_lint_tools.py`

**Interfaces:**
- Consumes: `LintFinding` (Task 2), `LinterConfig` (Task 1).
- Produces:
  - `ToolRun(tool: str, version: str | None, findings: list[LintFinding], problem: str | None)`.
  - `available(tool: str) -> bool` (ruff: `python -m ruff --version` succeeds; pylint: `find_spec("pylint")`).
  - `project_config(tool: str, root: Path) -> Path | None` — ruff: `ruff.toml`, `.ruff.toml`, or `pyproject.toml` containing `[tool.ruff`; pylint: `.pylintrc`, `pylintrc`, `setup.cfg` containing `[pylint`, or `pyproject.toml` containing `[tool.pylint`.
  - `run_ruff(files: list[Path], root: Path, cfg: LinterConfig) -> ToolRun`, `run_pylint(files: list[Path], root: Path, cfg: LinterConfig) -> ToolRun`.
  - `CHUNK = 150`.

- [ ] **Step 1: Write the failing tests** (pylint tests skip when `available("pylint")` is false, except under `CODELENS_REQUIRE_LIBCLANG` where they fail, matching CI):

```python
def test_ruff_default_rules_on_fixture(): ...      # codes found in bad.py include F401, F841, B006, S307, D103; no E501
def test_ruff_project_config_is_used(tmp_path): ... # pyproject [tool.ruff] select=["E501"], line-length=20 -> only E501
def test_ruff_codelens_mode_ignores_project_config(tmp_path): ...  # same pyproject, rules: codelens -> F401 etc., no E501
def test_ruff_project_exclude_is_honoured(tmp_path): ...  # [tool.ruff] extend-exclude=["pkg/bad.py"] -> nothing from bad.py
def test_pylint_default_is_errors_and_warnings(): ...  # W0611, W0612, W0102, W0123 present; no C0114/C0116
def test_paths_with_spaces_and_non_ascii(): ...    # the "my dir/naïve.py" finding has file == the fixture path (resolved)
def test_files_are_chunked(monkeypatch): ...       # CHUNK=2 over 5 files -> 3 ruff calls, same findings as CHUNK=150
def test_missing_tool(monkeypatch): ...            # python -m pylint unavailable -> ToolRun.problem == "pylint not installed: pip install codelens[python]", no findings
def test_crashing_tool(monkeypatch): ...           # subprocess returns exit 2 and stderr "boom" with no JSON -> problem starts "ruff failed" and contains "boom"
def test_clean_file_has_no_findings(): ...
```

- [ ] **Step 2: Run** `python -m pytest tests/test_lint_tools.py -q` — FAIL.
- [ ] **Step 3: Implement.** ruff: `[sys.executable, "-m", "ruff", "check", "--output-format", "json", "--no-fix", "--no-cache", "--exit-zero", "--force-exclude", *files]`, cwd `root`; codelens rules add `--isolated --select F,E9,B,S,D --config lint.pydocstyle.convention="pep257"`. pylint: `[sys.executable, "-m", "pylint", "--output-format=json2", f"--jobs={cfg.jobs}", "--exit-zero", *files]`, cwd `root`; codelens rules add `--rcfile=<an empty temporary file>` (so no project config is read) and `--disable=C,R,I`. Parse stdout as JSON; empty stdout with non-zero exit or unparsable output is a problem. Version from `--version` once per run.
- [ ] **Step 4: Run** the same — PASS.
- [ ] **Step 5: Commit** `"Python lint: run ruff and pylint as subprocesses with JSON output"`

---

### Task 4: Findings in the gate, standards and cache

**Files:**
- Modify: `codelens/lint/__init__.py`, `codelens/baseline.py` (`_standards_findings`), `codelens/standards/__init__.py` (`run_standards`)
- Test: `tests/test_lint_findings.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces:
  - `LintResult(findings: list[LintFinding], problems: list[str], versions: dict[str, str | None])`.
  - `run_linters(model, config) -> LintResult` — first-party Python modules only; memoised on `model._lint_result`; cached under `output.cache_dir / "lint" / <sha>.json`, key = tool versions, `config.python`, the project config files' contents and every input file's path and content hash.
  - `lint_breaches(model, config) -> list[Breach]` — one `Breach` per finding via the `_finding` helper in `codelens/standards/__init__.py` (statement fingerprint, enclosing function from `_enclosing_function`).
  - `lint_standards(result: LintResult) -> dict[str, Standard]`.
  - Problems are printed once, each as one `[codelens]` line in yellow.
- `_standards_findings`: when standards are disabled, extend with `lint_breaches`; when enabled, `run_standards` adds the lint findings to `raw` (and `lint_standards` to `standards`) before deviations, with `result.sources[key] = {tool}`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_findings_are_breaches_without_standards(tmp_path): ...  # python_lint fixture: compute_breaches has metric "ruff:B006" with category "advisory", function "f" (the enclosing function)
def test_findings_go_through_standards_when_enabled(tmp_path): ...  # standards enabled + a deviation for ruff:B006 on bad.py -> that finding is deviated, not active
def test_c_only_project_runs_no_linter(tmp_path, monkeypatch): ...  # subprocess.run patched to fail if called with "ruff"/"pylint"; C fixture; breaches unchanged
def test_second_run_uses_the_cache(tmp_path, monkeypatch): ...   # second compute_breaches on a fresh model: no linter subprocess, same breach ids
def test_cache_misses_when_a_file_changes(tmp_path): ...
def test_problem_line_and_run_continues(tmp_path, monkeypatch, capsys): ...  # ruff fails -> one line "ruff failed", pylint findings still present
def test_disabled_tool_does_not_run(tmp_path, monkeypatch): ...  # python.pylint.enabled: false -> no pylint call
```

- [ ] **Step 2: Run** `python -m pytest tests/test_lint_findings.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new tests plus `tests/test_baselines.py tests/test_standards*.py tests/test_pr_check.py tests/test_python_pipeline.py -q` — PASS.
- [ ] **Step 5: Commit** `"Python lint: ruff and pylint findings in the gate, standards and cache"`

---

### Task 5: doctor, docs and the full suite

**Files:**
- Modify: `codelens/cli/commands.py` (`doctor`), `README.md`, `docs/guide/getting-started.md` ("Python projects"), `docs/guide/reference.md` (`python:` section, rule keys, severity, defaults), `config.example.yaml`
- Test: `tests/test_python_c_only_off.py` (doctor test), `tests/test_docs.py`

- [ ] **Step 1: Write the failing test** `test_doctor_lists_python_linters`: Python-only config → output contains `ruff ` followed by a version and `pylint ` followed by a version or `not installed (pip install codelens[python])`; a C-only config prints neither.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement** and write the docs (each config key with its default, the default rule sets, severity and category mapping, de-duplication, the pylint licence note).
- [ ] **Step 4: Run** `python -m pytest tests/test_docs.py tests/test_python_c_only_off.py -q`, `python -m ruff check .`, then the full suite in the background — only failures that also fail on the base branch are allowed.
- [ ] **Step 5: Commit** `"Python lint: doctor and docs"`
