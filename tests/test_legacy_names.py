"""FWLens names still accepted after the rename to CodeLens: standard ids, finding ids, files and imports."""

import importlib
import json
import subprocess
import sys
import warnings

import yaml

from codelens import legacy
from codelens.baseline import load_baseline
from codelens.config import load_config
from codelens.pr_check import load_reference
from codelens.standards.deviations import MARKER_RE, load_deviations
from codelens.standards.rules import load_standards
from codelens.standards.triage import load_recategorisations, load_triage


def make_config(root, extra=""):
    cfg = root / "config.yaml"
    cfg.write_text("project:\n  source_dir: .\nscope:\n  first_party: [src]\ntool:\n  target: native\n" + extra)
    return load_config(cfg)


def test_standard_ids_and_keys_map_to_codelens():
    assert legacy.standard_id("fwlens-cstd") == "codelens-cstd"
    assert legacy.standard_id("misra-c-2012") == "misra-c-2012"
    assert legacy.rule_key("fwlens-hides:H1") == "codelens-hides:H1"
    assert legacy.rule_key("misra-c-2012:15.1") == "misra-c-2012:15.1"
    assert legacy.finding_id("src/a.c:f#2:fwlens-cstd:tabs") == "src/a.c:f#2:codelens-cstd:tabs"
    assert legacy.finding_id("src/a.c:fwlens:SEC-1") == "src/a.c:codelens:SEC-1"
    assert legacy.finding_id("src/fwlens:x.c:f:cyclomatic") == "src/fwlens:x.c:f:cyclomatic"


def test_config_accepts_old_standard_ids(tmp_path):
    cfg = make_config(tmp_path, "standards:\n  enabled:\n    - standard: fwlens-cstd\n"
                                "      options: { line-length: { max: 100 } }\n    - standard: fwlens\n")
    assert [s.standard for s in cfg.standards.enabled] == ["codelens-cstd", "codelens"]


def test_baseline_and_findings_files_from_fwlens_still_match(tmp_path):
    entry = {"id": "src/a.c:f:fwlens-cstd:tabs", "kind": "rule", "file": "src/a.c", "function": "f",
             "metric": "fwlens-cstd:tabs"}
    base = tmp_path / "baseline.json"
    base.write_text(json.dumps({"version": 2, "accepted": [entry]}))
    assert list(load_baseline(base)) == ["src/a.c:f:codelens-cstd:tabs"]
    findings = tmp_path / "findings.json"
    findings.write_text(json.dumps({"findings": [entry]}))
    assert load_reference(findings)[0]["metric"] == "codelens-cstd:tabs"


def test_deviation_triage_and_recategorisation_files_accept_old_ids(tmp_path):
    standards = load_standards([])
    rule = next(iter(standards["codelens"].rules))
    dev = tmp_path / "dev.yaml"
    dev.write_text(yaml.safe_dump({"deviations": [{"id": "D1", "standard": "fwlens", "rule": rule,
                                                   "type": "project", "justification": "j"}]}))
    assert load_deviations(dev, standards)[0].standard == "codelens"
    tri = tmp_path / "triage.yaml"
    tri.write_text(yaml.safe_dump({"triage": [{"id": f"src/a.c:f:fwlens:{rule}", "outcome": "false_positive",
                                               "reason": "r", "owner": "o"}]}))
    assert load_triage(tri)[0].id == f"src/a.c:f:codelens:{rule}"
    recat = tmp_path / "recat.yaml"
    category = standards["codelens"].rules[rule].category
    recat.write_text(yaml.safe_dump({"recategorisations": [{"standard": "fwlens", "rule": rule,
                                                            "category": category, "reason": "r"}]}))
    assert load_recategorisations(recat, standards)[0].standard == "codelens"


def test_inline_deviation_marker_accepts_both_names():
    assert MARKER_RE.search("/* fwlens-deviation: Rule 11.4 DEV-007 */").group("id") == "DEV-007"
    assert MARKER_RE.search("/* codelens-deviation: Rule 11.4 DEV-007 */").group("rule") == "11.4"


def test_old_history_db_is_used_until_a_new_one_exists(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)   # output paths are relative to the working directory
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "fwlens.db").write_bytes(b"")
    assert make_config(tmp_path).output.db_path.name == "fwlens.db"
    (tmp_path / "output" / "codelens.db").write_bytes(b"")
    assert make_config(tmp_path).output.db_path.name == "codelens.db"


def test_history_findings_are_renamed(tmp_path):
    from codelens import history_db
    path = tmp_path / "h.db"
    conn = history_db._connect(path)
    conn.execute("INSERT INTO runs (recorded_at) VALUES ('x')")
    conn.execute("INSERT INTO findings (run_id, finding_id, metric) VALUES "
                 "(1, 'src/a.c:f:fwlens-cstd:tabs', 'fwlens-cstd:tabs'), (1, 'src/a.c:f:cyclomatic', 'cyclomatic')")
    conn.commit()
    conn.close()
    rows = [tuple(r) for r in history_db._connect(path).execute("SELECT finding_id, metric FROM findings")]
    assert rows == [("src/a.c:f:codelens-cstd:tabs", "codelens-cstd:tabs"), ("src/a.c:f:cyclomatic", "cyclomatic")]


def test_fwlens_package_is_an_alias_for_codelens():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        old = importlib.import_module("fwlens.standards.cstd")
    assert old is importlib.import_module("codelens.standards.cstd")


def test_python_m_fwlens_runs_codelens():
    out = subprocess.run([sys.executable, "-m", "fwlens", "--help"], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "is now codelens" in out.stderr
