"""SARIF baselineState: new, worsened, unchanged and resolved findings against a reference (issue #2)."""

import json
import shutil
import subprocess

import pytest

from codelens.output.sarif import baseline_state, breach_to_result, build_rules, result_level
from codelens.pr_check import compare
from tests.test_pr_check import entries, fb
from tests.test_sarif_cli import project, run, validate


@pytest.fixture(autouse=True)
def no_ci_diff_base(monkeypatch):
    """A pull request build sets these, which turns on diff mode against that branch."""
    for name in ("GITHUB_BASE_REF", "CI_MERGE_REQUEST_DIFF_BASE_SHA"):
        monkeypatch.delenv(name, raising=False)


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


def commit_all(tmp_path, *more):
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "one"], *more):
        subprocess.run([*git, *args], check=True, capture_output=True)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_diff_mode_does_not_count_findings_outside_the_diff_as_resolved(tmp_path, monkeypatch):
    project(tmp_path)
    (tmp_path / "src" / "b.c").write_text(branches("other", 20, "c"))
    invoke(monkeypatch, tmp_path, "analyze", "--baseline", "b.json", "--update-baseline", "--accept-all")
    commit_all(tmp_path)
    with open(tmp_path / "src" / "b.c", "a") as f:
        f.write("int tiny(void) { return 0; }\n")
    invoke(monkeypatch, tmp_path, "analyze", "--baseline", "b.json", "--changed-since", "HEAD", "--sarif", "o.sarif")
    sarif_run = validate(tmp_path / "o.sarif")["runs"][0]
    files = {r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in sarif_run["results"]}
    assert files == {"src/b.c"}
    assert sarif_run["properties"]["codelens"]["comparison"]["resolved"] == 0


# --- compare and pr-comment ---------------------------------------------------------

FILES = {"c": "a.c", "cpp": "a.cpp", "python": "a.py"}
# Directory mode does not pick up .cpp files, a compile database does
CPP_CONFIG = ("project:\n  mode: compile_commands\n  source_dir: .\n  compile_commands: compile_commands.json\n"
              "scope:\n  first_party: [src]\ntool:\n  target: native\n")


def branches(name, count, lang):
    if lang == "python":
        body = "".join(f"    if a == {i}:\n        return {i}\n" for i in range(count))
        return f"def {name}(a):\n{body}    return 0\n\n\n"
    body = "".join(f"  if (a == {i}) {{ return {i}; }}\n" for i in range(count))
    return f"int {name}(int a) {{\n{body}  return 0;\n}}\n\n"


def calls(name, keyword, callee, lang):
    """A function whose body has nothing in common with `branches` or with another keyword and callee."""
    if lang == "python":
        body = "".join(f"    {keyword} z > {i}:\n        z = {callee}_{i}(z, {i})\n" for i in range(20))
        return f"def {name}(z):\n{body}    return z\n"
    body = "".join(f"  {keyword} (z > {i}) {{ z = {callee}_{i}(z, {i}); }}\n" for i in range(20))
    return f"int {name}(int z) {{\n{body}  return z;\n}}\n"


def invoke(monkeypatch, tmp_path, *args, exit_code=0):
    result = run(monkeypatch, tmp_path, *args)
    assert result.exit_code == exit_code, result.output
    return result


@pytest.mark.parametrize("lang", ["c", "cpp", "python"])
def test_compare_writes_every_state(lang, tmp_path, monkeypatch):
    project(tmp_path)
    (tmp_path / "src" / "a.c").unlink()
    source = tmp_path / "src" / FILES[lang]
    if lang == "cpp":
        entry = {"directory": str(tmp_path), "file": "src/a.cpp", "command": "c++ -c src/a.cpp"}
        (tmp_path / "compile_commands.json").write_text(json.dumps([entry]))
        (tmp_path / "config.yaml").write_text(CPP_CONFIG)

    source.write_text(branches("same", 20, lang) + branches("worse", 21, lang) + calls("gone", "while", "poll", lang))
    invoke(monkeypatch, tmp_path, "analyze", "--findings-json", "base.json")
    source.write_text(branches("same", 20, lang) + branches("worse", 30, lang) + calls("added", "if", "read", lang))
    invoke(monkeypatch, tmp_path, "compare", "--base", "base.json", "--sarif", "o.sarif")

    sarif_run = validate(tmp_path / "o.sarif")["runs"][0]
    got = {r["properties"]["function"]: r["baselineState"] for r in sarif_run["results"]
           if r["ruleId"] == "CODELENS-CYCLOMATIC_COMPLEXITY"}
    assert got == {"same": "unchanged", "worse": "updated", "added": "new", "gone": "absent"}
    comparison = sarif_run["properties"]["codelens"]["comparison"]
    assert (comparison["kind"], comparison["reference"]) == ("file", "base.json")
    assert comparison["languages"] == ["python" if lang == "python" else "c"]


def test_resolved_finding_of_a_retired_metric(tmp_path, monkeypatch):
    project(tmp_path)
    old = {"id": "src/x.c:f:old_metric", "kind": "function", "file": "src/x.c", "metric": "old_metric",
           "value": 9, "threshold": 1, "line": 7}
    (tmp_path / "base.json").write_text(json.dumps({"findings": [old]}))
    invoke(monkeypatch, tmp_path, "compare", "--base", "base.json", "--sarif", "o.sarif")
    sarif_run = validate(tmp_path / "o.sarif")["runs"][0]
    [result] = [r for r in sarif_run["results"] if r["baselineState"] == "absent"]
    assert (result["ruleId"], result["level"]) == ("old_metric", "warning")
    assert sarif_run["tool"]["driver"]["rules"][result["ruleIndex"]]["id"] == "old_metric"
    where = result["locations"][0]["physicalLocation"]
    assert (where["artifactLocation"]["uri"], where["region"]["startLine"]) == ("src/x.c", 7)


def test_compare_records_the_footprint_change(tmp_path, monkeypatch):
    from codelens.cli import commands
    project(tmp_path)
    pipeline = commands._run_pipeline

    def with_footprint(*args, **kwargs):
        model, config = pipeline(*args, **kwargs)
        model.footprint = {"flash_bytes": 1500, "ram_bytes": 90}
        return model, config

    monkeypatch.setattr(commands, "_run_pipeline", with_footprint)
    (tmp_path / "base.json").write_text(json.dumps(
        {"findings": [], "footprint": {"flash_bytes": 1000, "ram_bytes": 100}}))
    invoke(monkeypatch, tmp_path, "compare", "--base", "base.json", "--sarif", "o.sarif")
    comparison = validate(tmp_path / "o.sarif")["runs"][0]["properties"]["codelens"]["comparison"]
    assert (comparison["flashBytesChange"], comparison["ramBytesChange"]) == (500, -10)


def test_compare_sarif_without_a_reference(tmp_path, monkeypatch):
    project(tmp_path)
    invoke(monkeypatch, tmp_path, "compare", "--base", "missing.json", "--sarif", "o.sarif")
    assert states(tmp_path / "o.sarif") == {None}
    assert "comparison" not in validate(tmp_path / "o.sarif")["runs"][0]["properties"]["codelens"]


def test_sarif_with_current_is_refused(tmp_path, monkeypatch):
    project(tmp_path)
    (tmp_path / "base.json").write_text('{"findings": []}')
    result = invoke(monkeypatch, tmp_path, "compare", "--base", "base.json", "--current", "base.json",
                    "--sarif", "o.sarif", exit_code=2)
    assert "cannot be combined with --current" in result.output


def test_pr_comment_writes_sarif(tmp_path, monkeypatch):
    project(tmp_path)
    (tmp_path / "base.json").write_text('{"findings": []}')
    invoke(monkeypatch, tmp_path, "pr-comment", "--dry-run", "--base", "base.json", "--sarif", "o.sarif")
    validate(tmp_path / "o.sarif")
    assert states(tmp_path / "o.sarif") == {"new"}


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_compare_against_a_revision(tmp_path, monkeypatch):
    project(tmp_path)
    commit_all(tmp_path, ["branch", "reference"])
    invoke(monkeypatch, tmp_path, "compare", "--base-ref", "reference", "--sarif", "o.sarif")
    comparison = validate(tmp_path / "o.sarif")["runs"][0]["properties"]["codelens"]["comparison"]
    assert (comparison["kind"], comparison["reference"]) == ("revision", "reference")
    assert states(tmp_path / "o.sarif") == {"unchanged"}


@pytest.mark.parametrize("command", ["compare", "pr-comment"])
def test_help_does_not_suggest_code_scanning(command, tmp_path, monkeypatch):
    text = " ".join(invoke(monkeypatch, tmp_path, command, "--help").output.split())
    assert "--sarif" in text and "upload-sarif" not in text
