# Python support PR 3: Python coding standards (#145)

Parent design: `2026-12-23-python-support-design.md`. Builds on PR 2 (`2026-12-24-python-lint-design.md`):
ruff and pylint findings as `ruff:<code>` / `pylint:<id>` rule findings.

## Intent

The owner wants a compliance view for Python like the one MISRA gives C: "this project follows
PEP 8 except these deviations", with each guideline shown as checked, the counts, and the
deviation register. It is for the owner's own Python projects and CodeLens itself.

## Goals

- Built-in standards `pep8`, `pep257`, `pep484`, `python-security`, and `google-python` (off by
  default like every standard; listed as optional). Each lists its guidelines with a title, a short
  rationale in CodeLens's own words, how to fix, and the ruff and pylint codes that check it.
- Turning a standard on makes CodeLens check what it needs: its codes are added to the ruff and
  pylint runs, on top of the project's own selection or CodeLens's default (owner's choice).
- A finding a selected guideline covers is reported under that guideline (`pep8:naming`, from
  `ruff:N802`), with the tool code kept in the description and SARIF properties. Findings no
  selected guideline covers stay `ruff:` / `pylint:` findings as in PR 2.
- Standards carry a language. C standards never report a Python file; Python standards never
  report a C file. `standards list`, the compliance matrix and `standards report` show it.
- A `python-hides` standard reports suppressions that may hide a finding: a bare `# noqa`, a
  `# noqa: X` or `# pylint: disable=...` with no deviation reference nearby, and file-wide
  `# ruff: noqa`, `# flake8: noqa` or a module-level `# pylint: disable`.
- The compliance matrix for a Python fixture shows each PEP 8 / PEP 257 / PEP 484 guideline with
  status and counts.

## Non-goals

- Checking anything ruff and pylint cannot: guidelines that need judgement are `manual` rules
  (shown as "manual review" in the matrix, as for C).
- Reproducing the text of PEPs or the Google guide: titles and short paraphrases only.
- New checks written in CodeLens for Python, other than `python-hides`.

## Anti-goals

- A standard that shows guidelines as "no findings" because nothing checked them.
- Two findings for one problem (a `pep8:naming` and a `ruff:N802` for the same line).
- Any change for a C-only project or for a Python project with no Python standard selected
  (PR 2's results stay as they are).

## Approaches

1. **YAML standards with `tool_map` from ruff/pylint codes to guidelines; the selected standards'
   codes widen the linter runs** (picked). Reuses the standards loader, deviations, matrix and
   SARIF; the guideline list is data.
2. **Map in Python code** (a table in `codelens/lint/`). Rejected: the standards framework is YAML
   so users can add or override standards; a hard-coded table cannot be extended.
3. **Only report what the project's linter config checks, marking the rest "not assessed".**
   Rejected by the owner: the standard adds the checks it needs.

## Design

### Language

- `Standard.language` read from the existing `language:` key: `c` (the default when missing, so
  user rule files keep working) or `python`.
- Native, source, import and lint findings for a C standard are only kept for C files; a Python
  standard's only for `.py` files. The matrix, `standards list` and `standards report` show the
  language. A deviation for a C standard scoped to a `.py` path is not an error, it simply covers
  nothing.

### Python standards (YAML in `codelens/standards/builtin/`)

Each rule: `id`, `kind: rule` (or `recommendation`), `title`, `category`, `decidable`, `cwe`
(security), `notes` (rationale, paraphrased), `help`, and a check of type `import` or `manual`.
The standard's `tool_map` maps codes to rule ids, exact or with `*` patterns, keyed by tool:

```yaml
standard: {id: pep8, name: PEP 8 Style Guide for Python Code, revision: "2013-08-01 (rev 2023)", language: python,
           categories: [required, advisory]}
tool_map:
  ruff:   {"N8*": naming, "E1*": indentation, "E2*": whitespace, "W29*": whitespace, "E3*": blank-lines,
           "E501": line-length, "W505": line-length, "E4*": imports, "I001": imports, "E7*": statements, ...}
  pylint: {C0103: naming, C0301: line-length, C0321: statements, C0411: imports, ...}
```

Guidelines (builder fills in the full code lists from ruff's and pylint's rule catalogues):

- **pep8:** code layout (indentation, line length, line breaks around operators, blank lines,
  source encoding), imports (one per line, at top, grouping/order, no wildcard), whitespace in
  expressions and statements, trailing commas, comments (inline, block), naming conventions
  (modules, classes, functions, constants, arguments), programming recommendations
  (comparisons to None/booleans, `isinstance`, bare `except`, `return` consistency, lambda
  assignment, string prefix/suffix checks). Category: naming, imports and programming
  recommendations `required`; layout and whitespace `advisory`.
- **pep257:** one per docstring convention: present on public modules/classes/functions/methods,
  triple double quotes, one-line form, summary line, blank line after summary, closing quotes,
  imperative mood, no signature in the docstring (ruff `D1*`–`D4*` under the `pep257` convention;
  pylint `C0114`–`C0116`).
- **pep484:** annotations on public function arguments and returns (ruff `ANN0*`, `ANN2*`),
  no `Any` without need (`ANN401`), modern syntax (`UP006`, `UP007`, `UP035`, `UP037`), type
  comments not used (`UP` where available). `manual` rule: annotations are checked by a type checker.
- **python-security:** one rule per bandit group: injection (shell `S602`–`S607`, SQL `S608`,
  `eval`/`exec` `S102` `S307`, templates `S701`, `S702`), deserialisation (`S301`, `S302`, `S506`),
  cryptography (`S303`–`S305`, `S324`, `S311`), secrets (`S105`–`S107`), TLS (`S501`–`S504`),
  temp files (`S108`), network binding (`S104`), timeouts (`S113`), XML (`S313`–`S320`), asserts
  (`S101`), swallowed exceptions (`S110`, `S112`); CWE ids from PR 2's table. Category `required`.
- **google-python:** the subset ruff and pylint check (naming, imports, exceptions, default
  arguments, comprehensions, docstrings under the `google` convention, line length 80). Each
  other rule `manual`.

### Adding the checks a standard needs

- `run_linters` gets the codes of the **selected rules** of the selected Python standards (so
  `include_categories`, `include_ids` and `exclude_rules` narrow the run). ruff: the exact codes
  and prefixes in their `ruff` tool_maps (patterns turned into prefixes: `N8*` → `N8`) go to
  `--extend-select`, for the project's config as well as CodeLens's default. pylint: the message
  ids go to `--enable`.
- The standard wins over the project's own `ignore`/`disable` lists (owner's choice: "add the
  checks each standard needs"): a code the standard needs is checked even if the project ignores
  it; a deliberate ignore becomes a deviation. ruff gets the exact codes with `--extend-select`
  (an exact code is more specific than a project's prefix ignore such as `N`); a code the project
  ignores exactly, or in `per-file-ignores`, is re-enabled the way the builder finds ruff honours
  (tested: a project `ignore = ["N", "N802"]` still reports N802). pylint's `--enable` on the
  command line already wins over the rcfile's `disable`.
- Codes the installed ruff or pylint does not know are left out with one warning line (ruff
  rejects unknown selectors; the known list comes from `ruff rule --all --output-format json`
  and `pylint --list-msgs`, cached by tool version). A guideline is `not assessed` only when none
  of its codes could run (unknown, or the tool is missing or disabled).
- Line length (my call): E501/C0301 use the project's configured length; with CodeLens's default
  config it is 79 for `pep8` and 80 for `google-python` (`--config line-length=...`). If both are
  selected without a project config, 79.
- Docstring convention (my call): `pep257` sets ruff's convention to `pep257`, `google-python` to
  `google`, overriding the project's convention; selecting both is a config error.
- The cache key includes the added codes and settings.

### Mapping lint findings to guidelines

- In `run_standards`, a lint finding whose code maps to a selected rule of a selected Python
  standard is reported under that rule; otherwise it stays a `ruff:`/`pylint:` finding. One
  finding per tool finding: two codes on one line are two findings even under one guideline.
  Matching goes standard by standard in `standards.enabled` order, exact code then pattern, so
  the first selected standard that covers a code wins (a new helper; the C import path's
  `map_to_rule` is unchanged).
- Old names keep working (owner's choice): a baseline entry, deviation, triage entry or
  recategorisation keyed on the tool code (`ruff:N802`) matches the finding now reported as
  `pep8:naming` for that code, so turning a standard on churns nothing. Concretely the finding's
  id is computed from the tool-code key (`ruff:N802`), and the guideline is its displayed rule;
  deviations and triage match either key.
- Category and severity of a guideline finding come from the standard's YAML (`pep8:naming` is
  `required` though `ruff:N802` alone is low).
- `checked_by` in the matrix lists the tools the guideline's `tool_map` names and that ran
  (`ruff`, `pylint`, `ruff+pylint`), not only the tools that produced findings, so PR 2's
  `prefer` de-duplication does not hide a checker.
- A Python standard selected for a project with no Python files: its rows show
  `not assessed (no Python files)`; a C standard in a Python-only project likewise.
- The guideline finding keeps the tool code: description `"N802 Function name should be
  lowercase (pep8:naming)"`, and SARIF/JSON property `toolCode`.
- Matrix status follows the existing logic (`violated`, `deviated`, `no findings`,
  `manual review`), plus `not assessed` as above.
- Without standards enabled, PR 2's behaviour is unchanged.

### `python-hides`

A native `source` engine check, Python files only, comments read with `tokenize`:

| Rule | Reports | Category |
|---|---|---|
| PYHIDE-1 | bare `# noqa` (no codes) | high |
| PYHIDE-2 | `# noqa: X` with no deviation reference | medium |
| PYHIDE-3 | `# pylint: disable=...` on a line or block with no deviation reference | medium |
| PYHIDE-4 | file-wide `# ruff: noqa`, `# flake8: noqa`, or `# pylint: disable` at module level | high |
| PYHIDE-5 | `# type: ignore` with no error code | low |

The deviation reference rule is codelens-hides': a reference (`DEV-011`, "Deviation 4",
"deviation record", or the rule's `deviation_pattern`) in the same comment or within 15 lines
above.

## Left to the builder

The full code lists per guideline from the ruff and pylint rule catalogues (only codes that exist
in ruff >= 0.5 and pylint >= 3.0); the wording of titles, notes and help; fixture contents; how
the matrix renders the language column.
