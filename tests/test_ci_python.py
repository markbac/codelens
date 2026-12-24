"""CI on a Python-only repository and CodeLens on its own code (#139 PR 4)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from codelens.config import load_config

REPO = Path(__file__).parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "python_pkg"
SCHEMA = REPO / "tests" / "fixtures" / "sarif-schema-2.1.0.json"
BASH = shutil.which("bash")


def ci():
    return yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))


def test_self_config_is_valid_and_python_only():
    config = load_config(REPO / "ci" / "codelens-self.yaml")
    assert config.project.languages == ["python"]
    assert config.project.source_dir == (REPO / "codelens").resolve()
    assert not config.warnings


def test_dogfood_job_never_fails_the_build():
    jobs = ci()["jobs"]
    job = jobs["self"]
    assert "self" not in jobs["ci-passed"]["needs"]
    # actions: read lets upload-sarif read the workflow run (refused without it)
    assert job["permissions"] == {"actions": "read", "contents": "read", "security-events": "write"}
    steps = {s.get("name"): s for s in job["steps"]}
    assert steps["Analyse CodeLens"]["continue-on-error"] is True
    upload = steps["Upload SARIF to code scanning"]
    assert upload["continue-on-error"] is True and upload["uses"] == "github/codeql-action/upload-sarif@v4"
    assert "ci/codelens-self.yaml" in steps["Analyse CodeLens"]["run"]


def test_python_action_job_is_required():
    jobs = ci()["jobs"]
    assert "action-python" in jobs["ci-passed"]["needs"]
    steps = jobs["action-python"]["steps"]
    copy = next(s for s in steps if s.get("name") == "Copy the fixture out of the checkout")
    assert 'tests/fixtures/python_pkg "$RUNNER_TEMP/python-only"' in copy["run"]
    step = next(s for s in steps if s.get("uses") == "./")
    assert step["with"]["working-directory"] == "${{ runner.temp }}/python-only"
    assert step["with"]["config"] == "codelens-ci.yaml"
    load_config(FIXTURE / "codelens-ci.yaml")


def python_only_copy(tmp_path):
    work = tmp_path / "repo"
    shutil.copytree(FIXTURE, work)
    # any import of clang in the CodeLens process ends it: a Python-only run must not need libclang
    block = tmp_path / "block"
    (block / "clang").mkdir(parents=True)
    (block / "clang" / "__init__.py").write_text("import os\nos._exit(97)\n", encoding="utf-8")
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "codelens").write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" -m codelens "$@"\n',
                                   encoding="utf-8")
    os.chmod(shim / "codelens", 0o755)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(block), str(REPO)]),
           "PATH": str(shim) + os.pathsep + os.environ["PATH"], "PYTHONUTF8": "1"}
    return work, env


def run_bash(script, cwd, env):
    return subprocess.run([BASH, "-c", script], cwd=cwd, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=600)


@pytest.mark.skipif(BASH is None, reason="bash not installed")
def test_gitlab_template_runs_on_a_python_only_repo(tmp_path):
    work, env = python_only_copy(tmp_path)
    template = yaml.safe_load((REPO / "ci" / "gitlab" / "codelens.gitlab-ci.yml").read_text(encoding="utf-8"))
    job = template[".codelens"]
    env.update({k: str(v) for k, v in job["variables"].items()})
    env.update({"GITLAB_CI": "true", "CI_PROJECT_DIR": str(work), "CODELENS_CONFIG": "codelens-ci.yaml"})
    proc = run_bash("\n".join(job["script"]), work, env)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    report = json.loads((work / job["artifacts"]["reports"]["codequality"]).read_text(encoding="utf-8"))
    assert isinstance(report, list) and report and all(e["location"]["path"].endswith(".py") for e in report)


@pytest.mark.skipif(BASH is None, reason="bash not installed")
def test_action_analysis_step_runs_on_a_python_only_repo(tmp_path):
    work, env = python_only_copy(tmp_path)
    action = yaml.safe_load((REPO / "action.yml").read_text(encoding="utf-8"))
    step = next(s for s in action["runs"]["steps"] if s.get("name") == "Run CodeLens Analysis")
    env.update({"CODELENS_CONFIG": "codelens-ci.yaml", "CODELENS_BASELINE": "", "CODELENS_FAIL_ON_BREACH": "true",
                "CODELENS_EXTRA_ARGS": "", "CODELENS_SARIF": "true"})
    proc = run_bash(step["run"], work, env)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    jsonschema = pytest.importorskip("jsonschema")
    sarif = json.loads((work / "codelens.sarif").read_text(encoding="utf-8"))
    jsonschema.validate(sarif, json.loads(SCHEMA.read_text(encoding="utf-8")))
    uris = {r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in sarif["runs"][0]["results"]}
    assert uris and all(u.endswith(".py") for u in uris)
