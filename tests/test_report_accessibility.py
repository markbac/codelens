"""Structure and colour checks for the HTML report (#78).

The scripted browser audit (axe-core, keyboard, 390 px overflow) is not part of CI; these
tests keep the parts of it that can be checked from the generated HTML.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from tests.test_sarif_cli import project


class Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


@pytest.fixture(scope="module")
def report_html(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("report")
    cfg = project(tmp)
    import os

    from click.testing import CliRunner

    import main as codelens_main

    cwd = os.getcwd()
    os.chdir(tmp)
    try:
        res = CliRunner().invoke(codelens_main.cli, ["report", "--config", str(cfg)])
    finally:
        os.chdir(cwd)
    assert res.exit_code == 0, res.output
    return (tmp / "output" / "reports" / "codelens_report.html").read_text(encoding="utf-8")


def tags(html, name):
    c = Collector()
    c.feed(html)
    return [a for t, a in c.tags if t == name]


def test_viewport_meta_is_present(report_html):
    metas = tags(report_html, "meta")
    assert any(m.get("name") == "viewport" and "width=device-width" in m.get("content", "") for m in metas)


def test_tabs_are_a_keyboard_reachable_tablist(report_html):
    c = Collector()
    c.feed(report_html)
    tabs = [(t, a) for t, a in c.tags if a.get("role") == "tab"]
    assert len(tabs) == 15
    assert all(t == "button" for t, _ in tabs)
    assert sum(1 for _, a in tabs if a.get("aria-selected") == "true") == 1
    assert sum(1 for _, a in tabs if a.get("tabindex") == "0") == 1
    assert any(a.get("role") == "tablist" for _, a in c.tags)
    panes = {a["id"]: a for t, a in c.tags if a.get("role") == "tabpanel"}
    for _, a in tabs:
        pane = panes[a["aria-controls"]]
        assert pane["aria-labelledby"] == a["id"]


def test_every_pane_is_a_pane(report_html):
    assert "paneNone" not in report_html
    assert len(re.findall(r'class="pane( active)?" id="pane-', report_html)) == 15


def test_about_panel_does_not_push_the_scorecards_down(report_html):
    about = re.search(r"<details[^>]*>\s*<summary>About codelens", report_html)
    assert about and " open" not in about.group(0)


def test_report_uses_the_neutralino_ui_kit(report_html):
    # The kit is inlined (the report stays one self-contained file) before the report's own styles,
    # and the report's colour names come from the kit's tokens, so light, dark, colour and spacing
    # follow the kit's Appearance panel. The kit checks its own colours' contrast.
    kit = Path(__file__).parent.parent / "codelens" / "output" / "nt"
    assert (kit / "nt.css").read_text(encoding="utf-8")[:200] in report_html
    assert report_html.index("window.NT = {") < report_html.index("</head>")
    root = re.search(r":root \{(.*?)\}", report_html[report_html.index("--nt-page-max: 100%") - 900 :], re.S).group(1)
    for name in ("bg", "surface", "border", "text", "dim", "accent", "red", "yellow", "green"):
        assert re.search(rf"--{name}: var\(--nt-[a-z-]+\)", root), name
    assert 'data-app-type="tool"' in report_html and 'class="nt-shell-page" data-nt-nav="side"' in report_html
    assert "theme-btn" not in report_html and "toggleTheme" not in report_html
    assert "http://" not in report_html.split("</head>", 1)[0].replace("http://www.w3.org", "")


def test_about_shows_the_version_date_and_help(report_html):
    from codelens import __version__

    metas = {m.get("name"): m.get("content") for m in tags(report_html, "meta")}
    assert metas["nt-app-version"] == __version__
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", metas["nt-app-date"])
    assert metas["nt-app-help"] == "#tab-reference" and 'id="tab-reference"' in report_html
    assert '<template id="nt-about-more">' in report_html and "Report made" in report_html


def test_sections_are_grouped_in_the_side_menu(report_html):
    nav = report_html[report_html.index('<nav class="nt-nav tabs"') : report_html.index("</nav>")]
    assert re.findall(r'<div class="nt-kicker" aria-hidden="true">([^<]+)</div>', nav) == [
        "The code",
        "Risk and history",
        "Checks",
        "Reference",
    ]  # "Exports" only when there are exports
    assert nav.count('aria-current="page"') == 1
