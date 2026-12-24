# SARIF comparison states Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CodeLens SARIF says which findings are new, worsened, unchanged or resolved against a reference, so pr-pull can show CodeLens's own verdicts.

**Architecture:** The comparison already exists (`identity.match_findings`, used by the baseline gate and by `compare` / `pr-comment`). This work passes its `MatchResult` to the SARIF writer. Nothing is matched a second time, so the SARIF always agrees with the gate.

**Tech Stack:** Python 3.10+, click, pytest, jsonschema.

**Spec:** [codelens#2](https://github.com/markbac/codelens/issues/2). Consumer: [pr-pull#19](https://github.com/markbac/pr-pull/issues/19). The issue says FWLens; the tool is now CodeLens.

**Written against:** `markbac/codelens` `6e6505e` (0.30.0). Save this file in the repository as `docs/superpowers/plans/2026-12-24-sarif-baseline-state.md`.

## Before starting: decisions for the owner

The plan uses the recommended answer to each. Confirm them first.

1. **Resolved findings (`absent`) are written only by `compare --sarif` and `pr-comment --sarif`, not by `analyze` / `report --baseline`.** This departs from the issue. GitHub code scanning does not list `baselineState` among the properties it uses, so it would probably show resolved findings as open alerts. `action.yml` already uploads the output of `analyze --baseline --sarif`, so adding `absent` there would affect existing users. The new options have no existing users.
1. **`--sarif` with `--current` is refused.** A findings file has no model, so rule help, CWE data and metrics would be missing.
1. **C++ needs its own issue.** CodeLens parses every C-family file as C (`-x c`, `codelens/parser/ast_walker.py:869`). A `.cpp` file in the C subset works through `compile_commands`; a class method gave parse errors and no function findings. This plan covers the C subset only.

## Global Constraints

- State mapping: new = `new`; worsened = `updated`; unchanged, improved, moved, or loosely matched but not worse = `unchanged`; resolved = `absent`.
- Output without a reference is unchanged. All new run data goes in `runs[0].properties.codelens.comparison`, present only when there was a comparison.
- SARIF validates against `tests/fixtures/sarif-schema-2.1.0.json`.
- Do not change gating, exit codes, or the `codelens-finding/1` fingerprints. Fingerprints are already written, so that part of the issue is done.
- The version is already in `tool.driver.version`; do not repeat it.
- British English in docs. No version bump or release.

## Review Focus

- `--baseline` names a file that does not exist: no `baselineState` at all, rather than everything `new` (Task 2).
- A resolved finding's metric or rule no longer exists in this version: written as `absent` at level `warning`, not a `KeyError` (Task 1).
- `--update-baseline` with `--sarif`: no states, as nothing was compared (Task 2).
- A function moved to another file: one `unchanged` result, not `new` plus `absent` (Task 1).
- `compare` cannot find its reference: valid SARIF without states, exit code 0 (Task 3).

## Files

| File | Change |
|---|---|
| `codelens/output/sarif.py` | States, resolved results, `comparison` properties |
| `codelens/cli/commands.py` | Pass the comparison in; `--sarif` on `compare` and `pr-comment` |
| `tests/test_sarif_states.py` | New: all tests below |
| `docs/guide/gating-and-ci.md` | Document states, options and the code scanning warning |

### Setup

- [ ] Branch `feat/sarif-baseline-state` from `main`, then `pip install -e ".[dev,python]"`
- [ ] Run `python -m pytest -q tests/test_sarif_cli.py tests/test_identity.py tests/test_pr_check.py tests/test_baselines.py`. Expected: 54 passed.

### Task 1: States in the SARIF writer

**Files:** Modify `codelens/output/sarif.py`. Create `tests/test_sarif_states.py`.

**Interfaces:**

- Consumes: `identity.Match`, `identity.MatchResult`, `identity.NEW`, `pr_check.breaches_from_entries(entries) -> list[Breach]`
- Produces:

```python
@dataclass
class SarifComparison:
    result: MatchResult
    kind: str                       # "baseline" | "file" | "revision"
    reference: str                  # path as given (posix), or git revision
    include_absent: bool = False
    flash_change: int | None = None
    ram_change: int | None = None

def baseline_state(m: Match) -> str: ...            # "new" | "updated" | "unchanged"
def breach_to_result(b, rule_index, state: str | None = None) -> dict: ...
def generate_sarif_report(model, config, breaches=None, comparison: SarifComparison | None = None) -> dict: ...
def write_sarif_report(model, config, output_path, breaches=None, comparison: SarifComparison | None = None) -> Path: ...
```

- [ ] **Step 1: Write the failing tests.** Import `fb` and `entries` from `tests.test_pr_check` and `compare` from `codelens.pr_check`.

```python
@pytest.mark.parametrize("current, base, state", [
    (fb(), [], "new"),
    (fb(value=30), entries(fb(value=20)), "updated"),
    (fb(value=20), entries(fb(value=20)), "unchanged"),
    (fb(value=16), entries(fb(value=20)), "unchanged"),                    # improved
    (fb(file="src/util/b.c"), entries(fb(file="src/a.c")), "unchanged"),   # moved
])
def test_baseline_state(current, base, state):
    [match] = compare([current], base).result.matches
    assert baseline_state(match) == state


def test_result_has_no_state_without_a_comparison():
    index = {r["id"]: i for i, r in enumerate(build_rules())}
    assert "baselineState" not in breach_to_result(fb(), index)
    assert breach_to_result(fb(), index, "updated")["baselineState"] == "updated"


def test_level_of_a_retired_metric_is_warning():
    assert result_level(fb(metric="retired_metric")) == "warning"
```

- [ ] **Step 2:** Run `python -m pytest -q tests/test_sarif_states.py`. Expected: ImportError for `baseline_state`.
- [ ] **Step 3: Implement the interfaces above.**
    - Look states up by `id(match.current)`, so `breaches` must be the same objects that were compared.
    - When `include_absent`, turn `result.resolved` into breaches with `breaches_from_entries`, and append them after the current results with state `absent`. Their last known location comes from the entry.
    - Call `build_rules([*breaches, *absent], info)`, so every resolved finding's rule is declared and existing rule indexes do not move.
    - Leave `build_cwe` on the current breaches only: resolved findings must not count.
    - `result_level` falls back to `"warning"` for a metric not in `METRIC_INFO`.
    - Write `metrics["comparison"]` with these keys: `kind`, `reference`, `languages` (sorted `m.language` of `model.modules`), `new`, `worsened`, `unchanged`, `resolved` (counts), and `flashBytesChange` / `ramBytesChange` only when not `None`. `new`, `worsened` and `unchanged` count matches by `baseline_state`; `resolved` is `len(result.resolved)`, even when absent results are left out.
- [ ] **Step 4:** Run `python -m pytest -q tests/test_sarif_states.py tests/test_sarif_cli.py tests/test_identity.py tests/test_standards.py`. Expected: all pass. `pr_check` does not import `sarif`, so importing it there is not circular.
- [ ] **Step 5:** Commit: `SARIF: write baselineState and comparison details`

### Task 2: `analyze` and `report` with `--baseline`

**Files:** Modify `codelens/cli/commands.py` (`_emit_sarif`, `_handle_baseline`), `docs/guide/gating-and-ci.md`. Test: `tests/test_sarif_states.py`.

**Interfaces:**

- Consumes: `SarifComparison` from Task 1
- Produces: `_emit_sarif(model, config, path, breaches=None, comparison=None)`

- [ ] **Step 1: Write the failing test.**

```python
def states(path):
    results = json.loads(path.read_text(encoding="utf-8"))["runs"][0]["results"]
    return {r.get("baselineState") for r in results}


def test_analyze_writes_states_only_when_a_baseline_was_compared(tmp_path, monkeypatch):
    cfg, out = project(tmp_path), tmp_path / "o.sarif"

    def analyze(*extra):
        result = run(monkeypatch, tmp_path, "analyze", "--config", str(cfg),
                     "--baseline", "b.json", "--sarif", str(out), *extra)
        assert result.exit_code == 0, result.output
        return states(out)

    assert analyze() == {None}                                        # b.json does not exist yet
    assert analyze("--update-baseline", "--accept-all") == {None}
    assert analyze() == {"unchanged"}
    comparison = validate(out)["runs"][0]["properties"]["codelens"]["comparison"]
    assert (comparison["kind"], comparison["reference"], comparison["languages"]) == ("baseline", "b.json", ["c"])

    (tmp_path / "src" / "a.c").write_text("int f(int a) { return a; }\n")
    assert "absent" not in analyze()                                  # decision 1
```

`project`, `run` and `validate` come from `tests.test_sarif_cli`.

- [ ] **Step 2:** Run it. Expected: FAIL at `{"unchanged"}`, got `{None}`.
- [ ] **Step 3: Implement.** In `_handle_baseline`, move the existing `load_baseline` and `classify_against_baseline` calls above the report writers. Run them only when `baseline_path` is set and `update_baseline_flag` is not, and reuse that one result for the gate. Pass a `SarifComparison(result, "baseline", <path>)` only when the baseline file exists. `include_absent` stays `False`.
- [ ] **Step 4: Leave the `sarif` entry in `output.formats` alone.** `report` writes that file before the comparison, without states. The guide should say to use `--sarif` for states.
- [ ] **Step 5: Document it** next to the existing SARIF text in the guide: the state mapping, the `comparison` keys, and that a missing baseline file gives no states.
- [ ] **Step 6:** Run `python -m pytest -q tests/test_sarif_states.py tests/test_sarif_cli.py tests/test_baselines.py tests/test_diffmode.py`. Expected: all pass.
- [ ] **Step 7:** Commit: `analyze, report: SARIF states against --baseline`

### Task 3: `--sarif` on `compare` and `pr-comment`

**Files:** Modify `codelens/cli/commands.py` (`_build_comparison`, `compare_cmd`, `pr_comment`), `docs/guide/gating-and-ci.md`. Test: `tests/test_sarif_states.py`.

**Interfaces:**

- Consumes: `SarifComparison`, `_emit_sarif(..., comparison=None)`, the existing `_sarif_option`
- Produces: `_build_comparison(config_path, current_path, settings, sarif_path=None)`, which still returns the `Comparison`

- [ ] **Step 1: Write the failing tests.** One source file per language, analysed twice:

| Function | Base | Current | Expected state |
|---|---|---|---|
| `same` | 20 branches | 20 branches | `unchanged` |
| `worse` | 21 branches | 30 branches | `updated` |
| `gone` | 20 `while` loops calling `poll_<i>` | removed | `absent` |
| `added` | not there | 20 `if` statements calling `read_<i>` | `new` |

`gone` and `added` must have clearly different bodies, or they are matched as a rename.

```python
@pytest.mark.parametrize("lang", ["c", "cpp", "python"])
def test_compare_writes_every_state(lang, tmp_path, monkeypatch):
    ...  # write base source; analyze --findings-json base.json; write current source;
         # compare --base base.json --sarif o.sarif
    sarif_run = validate(tmp_path / "o.sarif")["runs"][0]
    got = {r["properties"]["function"]: r["baselineState"] for r in sarif_run["results"]
           if r["ruleId"] == "CODELENS-CYCLOMATIC_COMPLEXITY"}
    assert got == {"same": "unchanged", "worse": "updated", "added": "new", "gone": "absent"}
    assert sarif_run["properties"]["codelens"]["comparison"]["kind"] == "file"
```

For `cpp`, use `a.cpp`, a one-entry `compile_commands.json`, and this config. Directory mode does not pick up `.cpp`, and other `source_dir` values put the file out of scope:

```yaml
project:
  mode: compile_commands
  source_dir: .
  compile_commands: compile_commands.json
scope:
  first_party: [src]
tool:
  target: native
```

Add these too:

- `test_resolved_finding_of_a_retired_metric`: the base file has one finding with metric `old_metric`, no category, in `src/x.c`. Exit code 0, the SARIF validates, and `old_metric` is `absent`.
- `test_compare_sarif_without_a_reference`: `--base missing.json`. Exit code 0 and `states(out) == {None}`.
- `test_sarif_with_current_is_refused`: `--current base.json --sarif x.sarif`. Exit code 2 and `--current` in the output.
- `test_pr_comment_writes_sarif`: `pr-comment --dry-run --base base.json --sarif o.sarif`. Exit code 0 and the file validates.
- `test_compare_against_a_revision`: follow the git set-up in `test_findings_at_ref_runs_this_codelens_on_the_old_revision` (`tests/test_pr_check.py:292`), then `compare --base-ref <branch>`. `comparison["kind"] == "revision"` and `comparison["reference"]` is the ref as given.

- [ ] **Step 2:** Run them. Expected: exit code 2, `No such option: --sarif`.
- [ ] **Step 3: Implement.**
    - Add `@_sarif_option` to both commands and pass `sarif_path` through.
    - At the top of `_build_comparison`, raise `click.UsageError("--sarif needs the analysis, so it cannot be combined with --current.")` when both are given.
    - At the end, when `sarif_path` is set, call `_emit_sarif` with the same `current` list that was compared, `include_absent=True`, and the changes from `comparison.growth("flash_bytes")` and `comparison.growth("ram_bytes")`. Pass no comparison when there was no reference.
    - `kind` is `"file"` when the `--base` file was used, else `"revision"` with `settings.base_ref`. With both options given the file wins, as it does today.
- [ ] **Step 4: Document it.** Add `--sarif FILE` to the options table. Say that it includes resolved findings as `absent`, that it is meant for pr-pull and other tools that read `baselineState`, and that it should not be uploaded to GitHub code scanning. For CI, show `pr-comment --base-ref ... --sarif codelens.sarif` followed by an `upload-artifact` step named `codelens-sarif`.
- [ ] **Step 5: Run everything:** `python -m pytest -q` and `ruff check .`. Expected: no failures. Split the test files over four processes to finish in about two minutes.
- [ ] **Step 6:** Commit: `compare, pr-comment: --sarif with new, worsened and resolved findings`

## Done when

- [ ] Every state is covered for C, C-subset C++ and Python, and each file validates against the schema.
- [ ] `tests/test_sarif_cli.py` passes unedited, so output without a reference is unchanged.
- [ ] The pull request links codelens#2 and explains decision 1.

## Afterwards

- **pr-pull#19 should ship before anyone publishes the new `compare` SARIF for pr-pull.** Today's `parse_sarif` ignores `baselineState`, so it would list resolved findings as live ones.
- Update pr-pull#17 to #22: FWLens is now CodeLens, `markbac/code-quality` is now `markbac/codelens`, the metric standard is `codelens-metrics`, and the artifact is `codelens-sarif`.
- Raise a codelens issue for real C++ parsing (decision 3).
- Close codelens#3: its README link is already merged.
- CodeLens's own SARIF importer (`codelens/standards/importers.py:136`) also ignores `baselineState`, so it would import `absent` results as findings. Small follow-up, not part of this work.
