"""SARIF baselineState: new, worsened, unchanged and resolved findings against a reference (issue #2)."""

import json

import pytest

from codelens.output.sarif import baseline_state, breach_to_result, build_rules, result_level
from codelens.pr_check import compare
from tests.test_pr_check import entries, fb
from tests.test_sarif_cli import project, run, validate


@pytest.mark.parametrize("current, base, state", [
    (fb(), [], "new"),
    (fb(value=30), entries(fb(value=20)), "updated"),
    (fb(value=20), entries(fb(value=20)), "unchanged"),
    (fb(value=16), entries(fb(value=20)), "unchanged"),                    # improved
    (fb(file="src/util/b.c"), entries(fb(file="src/a.c")), "unchanged"),   # moved
], ids=["new", "worsened", "unchanged", "improved", "moved"])
def test_baseline_state(current, base, state):
    [match] = compare([current], base).result.matches
    assert baseline_state(match) == state


def test_result_has_no_state_without_a_comparison():
    index = {r["id"]: i for i, r in enumerate(build_rules())}
    assert "baselineState" not in breach_to_result(fb(), index)
    assert breach_to_result(fb(), index, "updated")["baselineState"] == "updated"


def test_level_of_a_retired_metric_is_warning():
    assert result_level(fb(metric="retired_metric")) == "warning"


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
    assert comparison["unchanged"] > 0 and comparison["new"] == comparison["worsened"] == comparison["resolved"] == 0

    (tmp_path / "src" / "a.c").write_text("int f(int a) { return a; }\n")
    assert "absent" not in analyze()          # code scanning would show resolved findings as open
    assert validate(out)["runs"][0]["properties"]["codelens"]["comparison"]["resolved"] > 0
