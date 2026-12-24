"""SARIF baselineState: new, worsened, unchanged and resolved findings against a reference (issue #2)."""

import pytest

from codelens.output.sarif import baseline_state, breach_to_result, build_rules, result_level
from codelens.pr_check import compare
from tests.test_pr_check import entries, fb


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
