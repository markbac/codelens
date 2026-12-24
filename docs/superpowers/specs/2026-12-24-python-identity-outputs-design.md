# Python support PR 4: identity, outputs, docs and dogfooding (#147, #148)

Parent design: `2026-12-23-python-support-design.md`. Builds on PRs 1–3.

## Intent

Python findings behave like C findings over time: a baseline survives moves, renames and
reformatting; every output and CI integration works on a Python-only repository; and CodeLens
runs on its own code in CI, which also gives pr_pull a real CodeLens Python SARIF to test against.

## What already works (PRs 1–2)

Qualified function names, baselines, `pr-check`, SARIF, GitHub annotations, GitLab Code Quality
and the HTML report already carry Python findings; `getting-started.md` and the README already
describe Python projects.

## Goals

1. **Identity that survives Python edits.** A Python function's fingerprint ignores comments,
   the docstring, the signature (so a rename matches by content) and formatting (so black or
   ruff format, including quote and parenthesis changes, does not break a match); the shape hash
   abstracts Python identifiers but keeps Python keywords. A rule finding's statement fingerprint
   ignores a trailing `#` comment. C fingerprints stay byte-identical.
2. **Report:** a language filter on the functions, files and hotspots views, shown only when the
   project has both languages; Python files in hotspots.
3. **CI on a Python-only repository:** the GitHub Action (`action.yml`) and the GitLab template
   (`ci/gitlab/codelens.gitlab-ci.yml`) run on a Python-only fixture end to end (an analysis, a
   PR check against a base revision, SARIF written).
4. **Docs:** `docs/guide/python.md` brings the Python material together (config, what is scanned,
   metrics and limits, documentation coverage, ruff/pylint and the project's own config, Python
   standards, deviations and `python-hides`, CI); `getting-started.md` keeps a short section
   linking to it.
5. **Dogfooding (owner's choice: report only):** a CI job runs CodeLens on its own Python code
   and uploads the SARIF to GitHub code scanning. It never fails the build.

## Non-goals

- SARIF `baselineState` (#140, separate).
- A gate on CodeLens's own findings (possible later with a committed baseline).
- Changing how C findings are matched.

## Anti-goals

- Any change to a C finding's id or fingerprint, or to existing baselines of C projects.
- A dogfood job that turns the build red, or that fails on a fork's PR because it cannot upload.

## Approaches (identity, the only part with real alternatives)

1. **Normalise through `ast`** (picked): parse the function's source, drop the docstring and the
   signature, `ast.unparse` the body, and tokenise that with Python's `tokenize` (comments and
   blank lines are already gone). Formatting, quotes, parentheses and comments cannot change the
   hash. Falls back to approach 2 for source that does not parse on its own (it always parsed once,
   in PR 1's walker, so this is only defensive).
2. **`tokenize` over the original text**, dropping COMMENT/NL tokens and the docstring: simple,
   but a black run that swaps quotes or rewraps parentheses changes the hash.
3. **Regex tweaks to the C tokeniser** (strip `#` comments, add Python keywords): smallest, but a
   `#` inside a string breaks it and the signature is still in the hash.

## Design notes

- `body_fingerprint(source, language="c")` and `statement_fingerprint(text, language="c")`;
  callers pass the function's or file's language. The C path is today's code, unchanged.
- Python statement fingerprint: the line's tokens from `tokenize` without COMMENT/NL, so
  `x = eval(s)  # TODO` and `x = eval(s)` match.
- Tests: a moved function (other file), a renamed function, a reformatted function (black-style
  quotes and wrapping), a comment and docstring edit, a body change that must not match; all
  through `match_findings`; plus a check that every C fingerprint in the existing fixtures is
  unchanged.
- Dogfood job: `.github/workflows/ci.yml` job "CodeLens on itself" with a config
  `ci/codelens-self.yaml` (`languages: [python]`, `source_dir: codelens`, excludes
  `tests/fixtures`), `codelens export --format sarif`, then `github/codeql-action/upload-sarif`
  with `continue-on-error: true` and `permissions: security-events: write`; the job is not part
  of "CI passed".
- Action/GitLab tests: run the action's steps (as the existing action test does) and the GitLab
  template's script lines against `tests/fixtures/python_pkg` with no libclang lookup (the
  pipeline's libclang guard from PR 1).

## Left to the builder

The report filter's markup; the exact contents of `python.md`; fixture details for the identity
tests.
