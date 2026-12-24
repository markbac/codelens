# Python coding standards (PR 3 of #139) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Built-in PEP 8, PEP 257, PEP 484, Python security and Google style standards, checked by ruff and pylint, with a language on every standard and `# noqa` / `# pylint: disable` reported as possibly hidden findings.

**Architecture:** Standards gain `language`; C engines and Python lint findings are filtered by it. Python standards are YAML whose `tool_map` maps ruff/pylint codes to guidelines; the selected guidelines' codes widen the linter runs; lint findings a selected guideline covers are reported under it while keeping their tool-code identity. A new source check reads Python comments with `tokenize` for suppressions.

**Tech Stack:** Python 3.10+, PyYAML, ruff and pylint as subprocesses (PR 2's `codelens/lint/`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-python-standards-design.md` (PR 2: `2026-12-24-python-lint-design.md`).

## Global Constraints

- C results unchanged: every existing C test passes untouched; a standard file without `language:` is `c`.
- With no Python standard selected, PR 2's lint findings, ids and SARIF are unchanged.
- Old names keep working: a finding reported as `pep8:naming` from `ruff:N802` has the id it had as `ruff:N802`; deviations, triage and recategorisations keyed `ruff:N802` match it.
- The standard wins over the project's ignore/disable lists for the codes it needs.
- Titles, notes and help are CodeLens's own short paraphrases; no PEP or Google guide text is copied.
- Only codes that exist in ruff >= 0.5 and pylint >= 3.0 go in `tool_map`s; codes the installed tool does not know are left out with one warning line, never a failed run.
- pylint is still only run as a subprocess; nothing imports it.

## Review Focus

1. A project whose own ruff config has `ignore = ["N", "N802"]` turns `pep8` on: N802 is still reported, as `pep8:naming`.
2. A Python project with a PR 2 baseline turns `pep8` on: `compare`/`--fail-on-breach` show no new and no fixed findings for the codes that moved under guidelines.
3. A `tool_map` code the installed ruff does not know (older ruff): one warning line, ruff still runs and the other codes are reported.
4. A mixed C + Python project with `misra-c-2012` and `pep8` both enabled: no MISRA finding on a `.py` file, no PEP 8 finding on a `.c` file, every matrix row shows its language.
5. `# noqa` inside a string or docstring is not a suppression; a `# noqa: F401` with `DEV-012` in a comment 10 lines above is not reported.

Each has a test in the task that owns the code (Tasks 3, 4, 3, 1, 5).

---

### Task 1: Standards carry a language

**Files:**
- Modify: `codelens/standards/rules.py` (`Standard.language`, `parse_standard`), `codelens/standards/__init__.py` (`run_standards`, `_native_hits`), `codelens/standards/sourcechecks.py` (`run_source_engines`), `codelens/standards/matrix.py`, `codelens/cli/commands.py` (`standards list`, `standards report`)
- Test: `tests/test_standards_language.py`

**Interfaces:**
- Produces: `Standard.language: str = "c"`; `LANGUAGES = {"c", "python"}` in rules.py; `findings_for_language(findings, standards) -> list[Breach]` (drops a finding whose file's language differs from its standard's: `.py` is python, everything else c); matrix rows gain `"language"`; `not_assessed_reason(rule, result) -> str | None` returning `"no Python files"` / `"no C files"`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_language_defaults_to_c(tmp_path): ...          # a rule file with no language: -> Standard.language == "c"
def test_unknown_language_is_a_rule_file_error(tmp_path): ...  # language: rust -> RuleFileError mentioning "language"
def test_builtin_c_standards_are_c(): ...               # every builtin except the Python ones has language "c"
def test_c_standard_never_reports_a_python_file(tmp_path): ...  # mixed fixture, codelens + misra-c-2012 enabled: no finding with file endswith ".py" and standard in C standards
def test_matrix_rows_show_language(tmp_path): ...       # build_matrix rows: "language" == "c" for misra rows
def test_python_standard_in_c_only_project_is_not_assessed(tmp_path): ...  # needs Task 2's pep8: mark xfail-free by using a tmp rule dir with a tiny language: python standard; status "not assessed", checked_by "no Python files"
def test_standards_list_shows_language(): ...           # CliRunner standards list output has a Language column with "c"
```

- [ ] **Step 2: Run** `python -m pytest tests/test_standards_language.py -q` — FAIL.
- [ ] **Step 3: Implement.** `run_source_engines` reads C files only for C standards (Task 5 adds the Python source files). `findings_for_language` runs on `raw` before deviations.
- [ ] **Step 4: Run** the new tests plus `tests/test_standards*.py tests/test_python_c_only_off.py -q` — PASS.
- [ ] **Step 5: Commit** `"Standards carry a language; C standards never report Python files"`

---

### Task 2: The Python standards

**Files:**
- Create: `codelens/standards/builtin/pep8.yaml`, `pep257.yaml`, `pep484.yaml`, `python-security.yaml`, `google-python.yaml`
- Create: `codelens/lint/catalogue.py`
- Test: `tests/test_python_standards.py`

**Interfaces:**
- Produces: `known_codes(tool: str) -> set[str] | None` in catalogue.py — ruff: `ruff rule --all --output-format json` (`code` of each), pylint: `pylint --list-msgs-enabled`-independent `--list-msgs` parsed for `(C0103)`-style ids; run through `tools.tool_command`; memoised per tool version on disk in `output.cache_dir/lint/catalogue-<tool>-<version>.json` and in memory; `None` when the tool is missing.
- Standards (ids): `pep8`, `pep257`, `pep484`, `python-security`, `google-python`, each `language: python`, `categories: [required, advisory]`, `severity_map: {required: warning, advisory: note}` except `python-security` (`required: error`).

- [ ] **Step 1: Write the failing tests:**

```python
def test_python_standards_load(): ...      # the five ids load; language "python"
def test_every_rule_has_notes_help_and_a_check(): ...  # notes and help non-empty; check type import or manual
def test_every_import_rule_is_mapped(): ...  # every import-type rule id is the target of >=1 tool_map entry
def test_tool_map_codes_exist(): ...       # every exact ruff code / prefix in tool_maps matches >=1 code in known_codes("ruff"); every pylint id is in known_codes("pylint") (skip pylint part when not installed)
def test_security_rules_carry_cwe(): ...   # every python-security import rule has a CWE; "S608" maps to a rule with "CWE-89"
def test_guideline_coverage(): ...         # pep8 has rule ids naming, imports, line-length, whitespace, blank-lines, indentation, statements, comparisons, exceptions; pep257 has docstring-present, summary-line, quotes; pep484 has public-annotations
def test_no_copied_text(): ...             # no notes/help longer than 400 characters
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Write the YAML** from the spec's guideline lists and the installed ruff/pylint catalogues, and `catalogue.py`. **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `"Python standards: PEP 8, PEP 257, PEP 484, Python security, Google style"`

---

### Task 3: Selected standards widen the linter runs

**Files:**
- Modify: `codelens/lint/__init__.py` (`run_linters`, `_cache_key`), `codelens/lint/tools.py` (`run_ruff`, `run_pylint`), `codelens/config.py` (`google-python` + `pep257` both enabled is a ConfigError, raised from `run_linters` setup as RuleFileError)
- Test: `tests/test_lint_widen.py`

**Interfaces:**
- Consumes: Task 1 `Standard.language`, Task 2 `known_codes`.
- Produces: `LintNeeds(ruff: list[str], pylint: list[str], line_length: int | None, convention: str | None)`; `lint_needs(standards: dict, rules: list[Rule]) -> LintNeeds` (selected Python rules only, `*` patterns → prefixes, unknown codes dropped and listed); `run_ruff(files, root, cfg, needs: LintNeeds | None = None)`, `run_pylint(..., needs=None)`; ruff gets `--extend-select <codes>` plus, for codes the project ignores, whatever ruff flag the implementer verifies re-enables them (test 1 below decides); `--config line-length=N` only with CodeLens's default config; `--config lint.pydocstyle.convention="..."` always when a convention is needed; pylint gets `--enable=<ids>`. `run_linters(model, config, needs=None)`; the cache key includes `needs`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_pep8_adds_naming_to_the_default_rules(tmp_path): ...     # codelens mode + pep8 selected: ruff finds N802 on a fixture with def BadName()
def test_standard_beats_project_ignore(tmp_path): ...             # project [tool.ruff.lint] ignore=["N","N802"], pep8 selected: N802 reported (Review Focus 1)
def test_pylint_enable_beats_rcfile_disable(tmp_path): ...        # .pylintrc disable=C0103, pep8 selected: C0103 reported (skip without pylint)
def test_only_selected_rules_widen(tmp_path): ...                 # pep8 with exclude_rules: [naming]: no N8 in the ruff command
def test_unknown_code_is_one_warning(tmp_path, monkeypatch, capsys): ...  # known_codes patched to omit "N802": one "[codelens]" line naming N802, ruff still runs, other codes reported (Review Focus 3)
def test_line_length_and_convention(tmp_path): ...                # codelens mode: pep8 -> line-length 79 (E501 on an 85-char line); google-python -> 80; project config with line-length 120 keeps 120
def test_pep257_and_google_together_is_an_error(tmp_path): ...    # RuleFileError mentioning both ids
def test_cache_key_changes_with_needs(tmp_path): ...
def test_no_python_standard_no_change(tmp_path, monkeypatch): ... # commands identical to PR 2's when no Python standard is selected
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** `run_standards` computes `lint_needs` from its selected rules and passes it to `run_linters` before the lint findings are read; `compute_breaches` without standards passes none. **Step 4: Run** the new tests plus `tests/test_lint_*.py -q` — PASS.
- [ ] **Step 5: Commit** `"Python standards widen the ruff and pylint runs"`

---

### Task 4: Lint findings reported under guidelines

**Files:**
- Modify: `codelens/baseline.py` (`Breach.tool_code`, `_assign_ordinals`), `codelens/standards/__init__.py` (`run_standards`), `codelens/standards/deviations.py` (`covers`), `codelens/standards/triage.py` (unchanged ids, verify), `codelens/standards/matrix.py` (`checked_by`, `not assessed`), `codelens/output/sarif.py` (`toolCode` property)
- Test: `tests/test_python_guidelines.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces: `Breach.tool_code: str | None = None` (`"ruff:N802"`), serialised in `to_dict` only when set; `_assign_ordinals` groups and keys by `b.tool_code or b.metric`; `guideline_for(f: LintFinding, standards: list[Standard], selected: set[str]) -> Rule | None` (per standard in `standards.enabled` order: exact code, then patterns); `covers()` also matches `dev.key == finding.tool_code`; recategorisation keyed on the tool code applies to the guideline finding's category.

- [ ] **Step 1: Write the failing tests:**

```python
def test_naming_finding_is_reported_under_pep8(tmp_path): ...   # metric "pep8:naming", tool_code "ruff:N802", category "required", description starts "N802 "
def test_uncovered_code_stays_a_tool_finding(tmp_path): ...     # B006 with only pep257 selected stays "ruff:B006"
def test_no_churn_when_a_standard_is_turned_on(tmp_path): ...   # breach ids with and without pep8 selected are identical for the same findings; diff_against_baseline reports 0 new, 0 fixed (Review Focus 2)
def test_tool_code_deviation_covers_guideline_finding(tmp_path): ...  # deviation standard ruff rule N802 -> the pep8:naming finding is deviated
def test_guideline_deviation_covers_it_too(tmp_path): ...       # deviation standard pep8 rule naming -> deviated
def test_two_codes_on_one_line_are_two_findings(tmp_path): ...  # E231 and E225 on one line -> two pep8:whitespace findings
def test_first_enabled_standard_wins(tmp_path): ...             # pep8 then google-python enabled: N802 -> pep8:naming; reversed order -> google-python:naming
def test_matrix_for_python_fixture(tmp_path): ...               # every pep8/pep257/pep484 import rule row: status in {violated, no findings, deviated}, checked_by in {ruff, pylint, ruff+pylint}, counts match findings (spec acceptance)
def test_sarif_has_tool_code(tmp_path): ...                     # result properties toolCode "ruff:N802" for the pep8:naming result
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** the new tests plus `tests/test_baselines.py tests/test_standards*.py tests/test_identity.py tests/test_lint_*.py tests/test_sarif*.py -q` — PASS.
- [ ] **Step 5: Commit** `"Python standards: lint findings reported under their guidelines, old names kept"`

---

### Task 5: `python-hides`: suppressions that may hide a finding

**Files:**
- Create: `codelens/standards/builtin/python-hides.yaml`, `codelens/standards/pyhides.py`
- Modify: `codelens/standards/sourcechecks.py` (Python source files for Python standards' `source` checks)
- Test: `tests/test_python_hides.py`, fixture `tests/fixtures/python_hides/` (one file per rule plus negatives)

**Interfaces:**
- Consumes: Task 1 language filtering; `hides.py`'s deviation-reference logic (`DEVIATION_REF` and the 15-line look-back), reused, not copied.
- Produces: source check `python_hidden_finding` (`match: {name: python_hidden_finding, check: <check>}`), checks `bare-noqa` (PYHIDE-1, high), `noqa-without-deviation` (PYHIDE-2, medium), `pylint-disable-without-deviation` (PYHIDE-3, medium), `file-wide-suppression` (PYHIDE-4, high), `bare-type-ignore` (PYHIDE-5, low); comments read with `tokenize.generate_tokens`, so strings and docstrings are never read as suppressions.

- [ ] **Step 1: Write the failing tests:**

```python
def test_bare_noqa(tmp_path): ...                  # "import os  # noqa" -> PYHIDE-1; "# noqa: F401" -> PYHIDE-2 not PYHIDE-1
def test_noqa_with_deviation_reference_is_not_reported(tmp_path): ...  # "# DEV-012 approved" 10 lines above "# noqa: F401" -> nothing (Review Focus 5)
def test_noqa_in_a_string_is_not_a_suppression(tmp_path): ...  # s = "# noqa" and a docstring containing "# noqa" -> nothing (Review Focus 5)
def test_pylint_disable_line_and_block(tmp_path): ...  # "# pylint: disable=W0612" -> PYHIDE-3; "# pylint: disable-next=..." too
def test_file_wide_suppression(tmp_path): ...      # "# ruff: noqa", "# flake8: noqa", module-level "# pylint: disable=..." before any statement -> PYHIDE-4
def test_bare_type_ignore(tmp_path): ...           # "# type: ignore" -> PYHIDE-5; "# type: ignore[attr-defined]" -> nothing
def test_python_hides_never_reads_c(tmp_path): ... # mixed fixture: no PYHIDE finding on .c files; codelens-hides finds nothing on .py files
def test_tokenize_error_is_skipped(tmp_path): ...  # an unterminated string file: no crash, no findings for that file
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** the new tests plus `tests/test_hides*.py tests/test_standards*.py -q` — PASS.
- [ ] **Step 5: Commit** `"python-hides: noqa and pylint: disable that may hide a finding"`

---

### Task 6: Docs and the full suite

**Files:**
- Modify: `docs/guide/standards.md` (a "Python standards" section: the five standards and python-hides, enabling them, what each adds to the ruff/pylint run, the standard beating the project's ignores, old names kept, deviations by tool code or guideline, line length and convention), `docs/guide/reference.md` (language column, the not-assessed reasons), `README.md`, `config.example.yaml` (a commented Python standards example)
- Test: `tests/test_docs.py`

- [ ] **Step 1:** Write the docs. **Step 2: Run** `python -m pytest tests/test_docs.py -q`, `python -m ruff check .`, `python -m mypy` — PASS.
- [ ] **Step 3:** Run the full suite in the background; only failures that also fail on main are allowed.
- [ ] **Step 4: Commit** `"Python standards: docs"`
