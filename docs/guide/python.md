# Python

[Back to the guide contents](../../CODELENS_GUIDE.md)

CodeLens analyses Python as well as C. A Python-only project needs no libclang, compiler or build
file; a repository with both languages is analysed in one run, each file by its own rules.

## Setting up

```yaml
project:
  source_dir: .
  languages: [python]      # leave out to detect C and Python from the files found
scope:
  exclude: [tests]
```

`codelens init` writes this for a folder with a `pyproject.toml` or `setup.py` and no C build
input. Without `project.languages`, a directory-mode project is judged by its files: C and C++
files mean C, `.py` files mean Python. A project read from a C build input (`.ewp`,
`compile_commands.json`, Keil or CubeIDE) stays C only unless `project.python_dir` or
`project.languages` asks for Python, so a helper script in a C project does not change its
results or baseline. `project.python_dir` points at the Python part of a mixed repository.

`doctor` shows the ruff and pylint versions (or how to install them) and skips the libclang and
compiler checks for a Python-only project. `dump-ast` and `debug-parse` are for C and C++ only.

## What is scanned

Every `.py` file under the folder except `.venv`, `venv`, `env`, `.tox`, `.nox`, `build`, `dist`,
`__pycache__`, `site-packages`, `*.egg-info`, `node_modules`, `.git`, anything `.gitignore`
ignores, and `scope.exclude`. Stub files (`.pyi`) are not scanned. A file that does not parse (a
syntax error, or not UTF-8) is one parse error; the rest still run.

## Metrics and limits

Python's own `ast` module gives each function and method the same metrics as C: cyclomatic and
cognitive complexity, Halstead, length, nesting depth, parameters, magic numbers and calls, plus
hotspots from git history. Python functions are judged by `thresholds.python` (see the
[reference](reference.md#thresholds)), which starts from the C limits and can override any of
them. Functions are named by where they sit: `Shape.area`, `parse.<locals>.convert`. Imports
between the project's own files count as module dependencies.

The C-only parts of the report (RTOS, function pointers, include hygiene, footprint) and the C
coding standards are left out for Python files. In a project with both languages, the Modules,
Functions and Hotspots tables have a language filter, and a count of the rows it shows.

## Documentation coverage

The share of public functions with a docstring, per file and overall, shown in the console
summary, the JSON export and the report. `thresholds.doc_coverage_min` above 0 reports each file
below it as a `doc_coverage` breach. See
[Documentation coverage](reference.md#documentation-coverage).

## ruff and pylint

ruff and pylint run on the Python files and their findings join the gate, the PR check, SARIF,
GitLab Code Quality and the report as rule findings such as `ruff:B006` or `pylint:W0612`.

- **Rules.** A project with its own ruff or pylint config gets its own rules; otherwise CodeLens
  uses a focused default: bugs, unused and undefined names, security and docstrings for ruff,
  errors and warnings for pylint. `python.ruff.rules` and `python.pylint.rules` choose
  (`auto`, `project`, `codelens`).
- **Severity.** Each finding's category is high, medium or low, an error, warning or note in
  SARIF. ruff's security codes carry their CWE.
- **Both tools.** When ruff and pylint report the same check at the same line, only the
  `python.prefer` tool's copy (default ruff) is kept.
- **pylint is optional** because of its GPL-2 licence:
  `pip install "codelens[python] @ git+https://github.com/markbac/codelens@v0.32.0"` adds it,
  and CodeLens only ever runs it as a separate process. ruff comes with CodeLens.
- **Cache.** Results are cached by file contents, tool versions and settings, so an unchanged
  tree runs neither tool.

See [`python`](reference.md#python) for every key.

## Coding standards

`pep8`, `pep257`, `pep484`, `python-security` and `google-python` report ruff and pylint findings
under their guidelines, and add the codes they need to the runs even when the project's own
config leaves them out. `python-hides` reports `# noqa`, `# pylint: disable` and
`# type: ignore` comments that may hide a finding. See
[Python coding standards](standards.md#python-coding-standards-pep-8-pep-257-pep-484-security-google).

## Deviations

A deviation names the tool as its standard and the code as its rule (`standard: ruff`,
`rule: B006`), or, with a Python standard enabled, the guideline (`standard: pep8`,
`rule: naming`); either covers the finding. A `standards.deviations_file` applies even with no
standard enabled. See [Deviations](standards.md#deviations).

## Baselines and the PR check

Python findings are matched to the baseline like C ones. A finding keeps its match when:

- its function is renamed, or moves to another file;
- comments or the docstring change, or the signature changes (arguments, annotations, decorators);
- the code is reformatted (black or ruff format: quotes, line wrapping, blank lines).

Function bodies are compared through Python's syntax tree, so only a change to what the code does
makes a finding new. A ruff or pylint finding keeps its identity when a Python standard starts
reporting it under a guideline. See [Baseline / breach gating](gating-and-ci.md#baseline--breach-gating).

## CI

The GitHub Action and the GitLab template work on a Python-only repository as they do on a C one:

```yaml
# GitHub
- uses: actions/checkout@v4
  with: { fetch-depth: 0 }
- uses: markbac/codelens@v0.32.0   # a tag or sha pins the version you run
  with:
    config: config.yaml
    baseline: baseline.json
    upload-sarif: "true"        # needs permissions: security-events: write
```

```yaml
# GitLab
include:
  - remote: https://raw.githubusercontent.com/markbac/codelens/main/ci/gitlab/codelens.gitlab-ci.yml
codelens:
  extends: .codelens
  variables:
    CODELENS_CONFIG: config.yaml
    CODELENS_BASELINE: baseline.json   # optional: gate with --fail-on-breach
```

See [The composite action](gating-and-ci.md#the-composite-action),
[GitLab integration](gating-and-ci.md#gitlab-integration) and the
[PR / MR quality check](gating-and-ci.md#pr--mr-quality-check).
