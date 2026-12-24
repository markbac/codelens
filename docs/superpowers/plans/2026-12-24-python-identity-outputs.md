# Python identity, outputs, docs and dogfooding (PR 4 of #139) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Python findings keep their identity through moves, renames and reformatting; the report, Action and GitLab template work on Python-only repositories; a Python guide page; CodeLens analyses itself in CI (report only).

**Architecture:** `identity.body_fingerprint` / `statement_fingerprint` take a language; Python goes through `ast` + `tokenize`, C keeps today's code. The rest is report markup, CI wiring and docs.

**Tech Stack:** Python 3.10+ (`ast.unparse`, `tokenize`), Jinja2 report template, GitHub Actions, GitLab CI YAML, pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-python-identity-outputs-design.md`.

## Global Constraints

- Every C fingerprint and id is byte-identical: `language="c"` is the default and runs today's code.
- The dogfood job never fails the build and is not in "CI passed"'s `needs`.
- No new dependencies.

## Review Focus

1. A Python function whose body is only a docstring (or `...`): fingerprint is stable and does not match every other empty function by content alone beyond what C does for empty bodies.
2. A function with decorators, a multi-line signature and a return annotation: renaming it or changing the annotation keeps the content hash.
3. A rule finding on a line inside a multi-line statement (a string spanning lines): the statement fingerprint does not raise on a `tokenize` error and falls back to the C tokeniser.
4. A mixed project's report: the language filter hides C rows when "Python" is picked and the counts in the header follow it.
5. The dogfood job on a fork's pull request (no `security-events: write`): the upload step fails softly and the job is green.

Each has a test in the task that owns the code (Tasks 1, 1, 1, 2, 3).

---

### Task 1: Python fingerprints

**Files:**
- Modify: `codelens/identity.py` (`body_fingerprint(source, language="c")`, `statement_fingerprint(text, language="c")`, new `_python_body_tokens(source) -> list[str] | None`, `_python_line_tokens(text) -> list[str] | None`, `PY_KEYWORDS = frozenset(keyword.kwlist + keyword.softkwlist)`), `codelens/baseline.py:157`, `codelens/standards/engines.py:328`, `codelens/standards/__init__.py` (`_finding` passes the file's language), `codelens/lint/__init__.py` (Python)
- Test: `tests/test_python_identity.py`

**Interfaces:**
- Produces: `body_fingerprint(source: str, language: str = "c") -> dict` (same keys); `statement_fingerprint(text: str, language: str = "c") -> dict`. Python body: `textwrap.dedent` the source, `ast.parse`, take the first `FunctionDef`/`AsyncFunctionDef`, drop a leading docstring, `ast.unparse` each body statement, tokenise with `tokenize.generate_tokens` keeping NAME/OP/NUMBER/STRING (strings as written by `unparse`) and INDENT/DEDENT as `"<in>"`/`"<de>"`; abstraction keeps `PY_KEYWORDS`. Any `SyntaxError`/`tokenize.TokenError` → today's C path on the same text.

- [ ] **Step 1: Write the failing tests:**

```python
def test_c_fingerprints_are_unchanged(): ...        # body_fingerprint/statement_fingerprint of the C fixture functions equal values computed with language omitted, and equal a stored golden for tests/fixtures/doc_c/doc.c
def test_rename_keeps_the_content_hash(): ...       # def total(xs) vs def sum_all(xs) with same body: body_hash equal
def test_signature_changes_keep_the_hash(): ...     # added decorator, wrapped multi-line signature, changed annotations: body_hash equal (Review Focus 2)
def test_reformatting_keeps_the_hash(): ...         # 'a' -> "a", wrapped call in parens, trailing commas, extra blank lines: equal
def test_comments_and_docstring_do_not_count(): ... # added # comment and edited docstring: equal
def test_body_change_changes_the_hash(): ...        # x + 1 -> x + 2: body_hash differs, shape_hash equal
def test_python_keywords_survive_abstraction(): ... # shape tokens contain "for", "in", "return", not "ID" for them
def test_docstring_only_function(): ...             # stable across two calls; ntokens small but > 0 (Review Focus 1)
def test_statement_fingerprint_ignores_trailing_comment(): ...  # "x = eval(s)  # TODO" == "x = eval(s)"
def test_statement_fingerprint_survives_tokenize_error(): ...   # '"""unterminated' -> no exception (Review Focus 3)
def test_moved_and_renamed_python_function_matches_baseline(tmp_path): ...  # match_findings: a breach moved to another file and renamed -> status "moved", tier "content"; reformatted -> matched
```

- [ ] **Step 2: Run** `python -m pytest tests/test_python_identity.py -q` — FAIL.
- [ ] **Step 3: Implement** and pass `func.language` / the file's language at the three call sites.
- [ ] **Step 4: Run** the new tests plus `tests/test_identity.py tests/test_baselines.py tests/test_lint_*.py tests/test_python*.py -q` — PASS.
- [ ] **Step 5: Commit** `"Identity: Python fingerprints ignore comments, docstrings, signature and formatting"`

---

### Task 2: Report language filter

**Files:**
- Modify: `codelens/output/html_report.py` (rows carry `language`; `meta.languages`), `codelens/output/templates/` (the report template and `report.js`: a filter control `All | C | Python` above the functions, files and hotspots tables, only when `meta.languages` has both; it hides rows and updates the visible counts)
- Test: `tests/test_python_report.py`

- [ ] **Step 1: Write the failing tests:**

```python
def test_rows_carry_language(tmp_path): ...          # mixed_c_python report data: every function/file/hotspot row has "language"
def test_filter_only_for_mixed_projects(tmp_path): ...  # python_pkg report HTML has no element id="lang-filter"; mixed has one with options C and Python
def test_python_functions_in_hotspots(tmp_path): ... # python_pkg with git history fixture: a Python function in hotspot rows
def test_filter_hides_rows_and_counts(tmp_path): ... # Playwright on the mixed report (skip if playwright missing): pick Python -> no row with data-language="c" visible; the functions count in the header equals the visible rows (Review Focus 4)
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** the new tests plus `tests/test_html*.py tests/test_python_c_only_off.py -q` — PASS.
- [ ] **Step 5: Commit** `"Report: language filter for mixed C and Python projects"`

---

### Task 3: CI on Python-only repositories and dogfooding

**Files:**
- Create: `ci/codelens-self.yaml` (`project: {source_dir: codelens, languages: [python]}`, `scope.exclude: [tests/fixtures]`, outputs under `codelens-self/`)
- Modify: `.github/workflows/ci.yml` (job "Composite action on a Python fixture" using `./` on `tests/fixtures/python_pkg`; job "CodeLens on itself": `pip install -e ".[python]"`, `python -m codelens export --config ci/codelens-self.yaml --format sarif`, `github/codeql-action/upload-sarif@v3` with `continue-on-error: true`, `permissions: {contents: read, security-events: write}`; neither in `ci-passed.needs` except the Python action job, which is), `tests/test_gitlab.py` or new `tests/test_ci_python.py`
- Test: `tests/test_ci_python.py`

- [ ] **Step 1: Write the failing tests:**

```python
def test_self_config_is_valid_and_python_only(): ...       # load_config(ci/codelens-self.yaml): languages ["python"], no warnings
def test_dogfood_job_never_fails_the_build(): ...          # ci.yml: job "self" exists, is not in ci-passed needs, upload step continue-on-error true, permissions security-events write (Review Focus 5)
def test_python_action_job_is_required(): ...              # ci.yml: python action job in ci-passed needs
def test_gitlab_template_runs_on_a_python_only_repo(tmp_path, monkeypatch): ...  # the template's codelens script lines (pip lines skipped), run with python -m codelens on a copy of python_pkg with CI vars set: exit 0, SARIF/codequality file written, libclang never located
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** the new tests plus `tests/test_docs.py -q` and `python -m codelens export --config ci/codelens-self.yaml --format sarif` locally (exit 0, SARIF validates with `tests` schema helper) — PASS.
- [ ] **Step 5: Commit** `"CI: Python-only action job and CodeLens on its own code (report only)"`

---

### Task 4: Python guide page and the full suite

**Files:**
- Create: `docs/guide/python.md`
- Modify: `docs/guide/getting-started.md` (short section linking to it), `README.md`, `CODELENS_GUIDE.md` index if it lists guide pages
- Test: `tests/test_docs.py`

- [ ] **Step 1:** Write `python.md` per the spec's list; move detail out of getting-started into it.
- [ ] **Step 2: Run** `python -m pytest tests/test_docs.py -q`, `python -m ruff check .`, `python -m mypy` — PASS.
- [ ] **Step 3:** Full suite in the background; only failures that also fail on main are allowed.
- [ ] **Step 4: Commit** `"Docs: Python guide page"`
