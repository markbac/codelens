"""Running this CodeLens in a subprocess, from a checkout or installed, never the analysed tree's copy."""

import json
import subprocess

from codelens.selfrun import codelens_command


def test_runs_this_codelens_and_not_one_in_the_working_folder(tmp_path):
    fake = tmp_path / "codelens"
    fake.mkdir()
    (fake / "__init__.py").write_text("raise SystemExit('the analysed tree was imported')\n", encoding="utf-8")
    (fake / "__main__.py").write_text("raise SystemExit('the analysed tree was imported')\n", encoding="utf-8")
    proc = subprocess.run(codelens_command("config-schema"), cwd=tmp_path, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "project" in json.loads(proc.stdout)["properties"]
