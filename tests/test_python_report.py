"""The HTML report's language filter for mixed C and Python projects (#139 PR 4)."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from codelens.config import load_config
from codelens.output.html_report import generate_html_report
from codelens.parser.pipeline import run_pipeline

FIXTURES = Path(__file__).parent / "fixtures"


def build(tmp_path, fixture, languages="", git=False):
    shutil.copytree(FIXTURES / fixture, tmp_path / "src")
    root = tmp_path / "src"
    if git:
        run = lambda *a: subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)  # noqa: E731
        run("init", "-q")
        run("-c", "user.name=t", "-c", "user.email=t@example.invalid", "add", "-A")
        run("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "one")
        for py in root.rglob("*.py"):
            py.write_text(py.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
        run("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qam", "two")
    cfg = root / "config.yaml"
    lang = f"  languages: [{languages}]\n" if languages else ""
    cfg.write_text(f"project:\n  source_dir: .\n{lang}output:\n  reports_dir: {tmp_path.as_posix()}/o/r\n"
                   f"  exports_dir: {tmp_path.as_posix()}/o/e\n  cache_dir: {tmp_path.as_posix()}/o/c\n", encoding="utf-8")
    config = load_config(cfg)
    if git:                                   # hotspots come from the CLI's later steps
        from codelens.cli.commands import _run_pipeline
        model, config = _run_pipeline(cfg)
    else:
        model = run_pipeline(config)
    return model, config, generate_html_report(model, config).read_text(encoding="utf-8")


def rows(html, table):
    body = html.split(f'id="{table}"', 1)[1].split("</table>", 1)[0]
    return re.findall(r'<tr data-language="(\w+)"', body)


def test_rows_carry_language(tmp_path):
    model, config, html = build(tmp_path, "mixed_c_python", "c, python")
    assert set(rows(html, "func-table")) == {"c", "python"}
    assert set(rows(html, "mod-table")) == {"c", "python"}


def test_filter_only_for_mixed_projects(tmp_path):
    _, _, mixed = build(tmp_path / "m", "mixed_c_python", "c, python")
    assert 'class="lang-filter"' in mixed and '<option value="python">Python</option>' in mixed
    _, _, only = build(tmp_path / "p", "python_pkg")
    assert 'class="lang-filter"' not in only
    assert set(rows(only, "func-table")) == {"python"}


def test_python_functions_in_hotspots(tmp_path):
    model, config, html = build(tmp_path, "mixed_c_python", "c, python", git=True)
    if not model.git_available:
        pytest.skip("git history not available")
    assert "python" in rows(html, "hotspot-table")


NODE_HARNESS = r"""
const src = require('fs').readFileSync(process.argv[2], 'utf8');
const start = src.indexOf('// Text filter per table'), end = src.indexOf('// Table sort');
function row(lang, text) { return {dataset: {language: lang}, textContent: text, style: {display: ''}}; }
const rows = [row('c', 'drv_init drv.c'), row('python', 'main gen.py'), row('python', 'helper gen.py')];
const count = {dataset: {table: 'func-table', noun: 'functions'}, textContent: ''};
const select = {value: ''};
global.document = {
  getElementById: id => id === 'func-table' ? {querySelectorAll: () => rows} : null,
  querySelectorAll: sel => sel === '.lang-filter' ? [select]
    : sel.startsWith('.lang-count') ? [count] : [],
};
eval(src.slice(start, end) + '; global.setLanguage = setLanguage; global.filterTable = filterTable;');
const visible = () => rows.filter(r => r.style.display !== 'none').map(r => r.dataset.language).join(',');
const out = [];
setLanguage('python'); out.push([visible(), count.textContent, select.value]);
filterTable('func-table', 'helper'); out.push([visible(), count.textContent]);
setLanguage(''); out.push([visible(), count.textContent]);
filterTable('func-table', ''); out.push([visible(), count.textContent]);
console.log(JSON.stringify(out));
"""


def test_filter_script_combines_language_and_text(tmp_path):
    import json
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    harness = tmp_path / "harness.js"
    harness.write_text(NODE_HARNESS, encoding="utf-8")
    js = Path(__file__).parent.parent / "codelens" / "output" / "templates" / "report.js"
    out = json.loads(subprocess.run([node, str(harness), str(js)], capture_output=True, text=True, check=True).stdout)
    assert out == [["python,python", "2 of 3 functions", "python"],
                   ["python", "1 of 3 functions"],
                   ["python", "1 of 3 functions"],
                   ["c,python,python", ""]]
