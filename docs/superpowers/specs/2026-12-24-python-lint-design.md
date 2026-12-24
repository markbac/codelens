# Python support PR 2: ruff and pylint findings (#143, #144)

Parent design: `2026-12-23-python-support-design.md`. Builds on PR 1 (Python files in the model).

## Intent

The owner runs CodeLens on their own Python projects and on CodeLens itself, and wants ruff and
pylint findings in the same gate, baselines, deviations, PR comment, SARIF and report as the C
findings, without running the linters separately.

## Goals

- CodeLens runs ruff (a core dependency, MIT) and pylint (the `codelens[python]` extra, GPL-2) on
  the Python files in scope, as subprocesses with JSON output. pylint is never imported.
- Each finding becomes a CodeLens rule finding with a stable rule key, severity and (ruff `S`) a
  CWE id, so everything downstream treats it like any other finding.
- A project's own linter config is used when it has one; otherwise a focused CodeLens default.
- A missing or failing linter is one clear line, never a crash, and never fails a C-only run.

## Non-goals

- Python coding standards (PEP 8, PEP 257, PEP 484 as standards with rationale and deviations
  guidance) and hidden-finding checks for `# noqa` / `# pylint: disable`: PR 3.
- Running ruff fixes, or any linter on C files.

## Anti-goals

- A first run on an ordinary project that is mostly noise (line length, naming, annotations).
- Any change to a C-only project's findings, ids or runtime (no linter runs without Python files).
- Importing pylint into the CodeLens process.

## Approaches

1. **Built-in `ruff` and `pylint` standards whose rules are created from the tool codes**
   (picked). Findings go through the existing standards path (`run_standards`), keyed
   `ruff:<code>` / `pylint:<symbol-id>`, so baselines, deviations, triage, PR check and SARIF need no
   new mechanism. PR 3's Python standards map the same codes with `tool_map`.
2. **Only `standards.imports` result files** (the cppcheck/clang-tidy model): the user runs the
   linters. Rejected: the owner wants CodeLens to run them, and `map_to_rule` would drop every
   finding until PR 3's standards exist.
3. **A separate "lint" finding kind outside standards.** Rejected: duplicates baselines,
   deviations and outputs.

## Design

### Rule selection (owner's choice: focused default)

- **ruff:** the project's config when it has one (`[tool.ruff]` in `pyproject.toml`, `ruff.toml`,
  `.ruff.toml`, found by ruff itself from the files). Otherwise CodeLens's default:
  `F` (pyflakes), `E9` (syntax/IO errors), `B` (bugbear), `S` (bandit security), `D` (PEP 257
  docstrings, `pydocstyle.convention = "pep257"`).
- **pylint:** the project's `.pylintrc`, `pylintrc`, `setup.cfg [pylint]` or `pyproject.toml
  [tool.pylint]` when present. Otherwise errors and warnings only (`--disable=C,R,I`).
- Config, under `python:` (new section):

  ```yaml
  python:
    ruff:   {enabled: true, rules: auto}     # auto = project config if found, else codelens
    pylint: {enabled: true, rules: auto, jobs: 0}   # jobs 0 = one per CPU
    prefer: ruff                             # which copy of a finding both tools report
  ```

  `rules` is `auto`, `project` or `codelens`. `codelens` ignores the project's config.

### Findings

- Rule key `ruff:<code>` (`ruff:B006`) or `pylint:<id>` (`pylint:W0612`), title from the tool's
  rule name / symbol, category from severity: High → `required`, Medium → `advisory`, Low →
  `advisory` (matching how other standards' categories gate).
- Severity: pylint `fatal`/`error` High, `warning` Medium, `refactor`/`convention` Low, `info`
  dropped. ruff by family: `F`, `E9`, `S`, `B`: High for `F`/`E9`/`S`, Medium for `B`; `D` and every
  other family Low.
- CWE: a table for ruff `S` codes (e.g. `S307` eval → CWE-95, `S105` hard-coded password →
  CWE-259, `S602` shell → CWE-78, `S301` pickle → CWE-502), shown wherever CWE is shown today.
- Fingerprint: the statement text at the line, like other rule findings.

### De-duplication

A small table pairs codes that report the same thing (`F401`↔`W0611` unused import, `F841`↔
`W0612` unused variable, `B006`↔`W0102` mutable default, `E999`↔`E0001` syntax error,
`F821`↔`E0602` undefined name, `S307`↔`W0123` eval, and a few more). When both report the same
file and line, the `prefer` tool's copy is kept.

### Running

- One ruff call over all Python files in scope (`ruff check --output-format json --no-fix`,
  with `--isolated --select ...` for the codelens default); cwd the project root so ruff finds its
  config. One pylint call with `--output-format=json2 --jobs N`.
- Results cached in `output.cache_dir/lint/` keyed by tool, version, rule choice, config file
  contents and each file's hash; an unchanged tree runs no linter.
- Missing tool: one line ("pylint not installed: pip install codelens[python]") and its findings
  are skipped; a crash or unreadable output: one line with the tool's stderr tail. Neither fails
  the run.
- `doctor` lists each tool's version or that it is missing, only when Python is analysed.

## Left to the builder

The exact de-duplication pairs beyond those listed; the full `S`→CWE table; where in the
pipeline the linters run (once per analysis, before `run_standards`); test fixtures.
