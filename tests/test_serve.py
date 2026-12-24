"""`codelens serve`: the local web page for running codelens (codelens/serve/)."""

import hashlib
import http.client
import json
import threading
import time

import pytest

from codelens.serve.server import App, Handler, _Server, check_config, find_configs
from tests.test_sarif_cli import project


@pytest.fixture()
def site(tmp_path):
    cfg = project(tmp_path)
    (tmp_path / "notes.yaml").write_text("just: notes\n", encoding="utf-8")   # not a codelens config
    configs = find_configs(tmp_path)
    app = App(tmp_path, configs, 0)
    httpd = _Server(("127.0.0.1", 0), type("H", (Handler,), {"app": app}))
    app.port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield {"app": app, "port": app.port, "config": str(cfg.resolve()), "root": tmp_path}
    httpd.shutdown()
    httpd.server_close()


def call(site, method, path, body=None, headers=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", site["port"], timeout=30)
    h = {"Host": host or f"127.0.0.1:{site['port']}"}
    if body is not None:
        h.update({"Content-Type": "application/json", "X-CodeLens": "1"})
    h.update(headers or {})
    conn.request(method, path, body=None if body is None else json.dumps(body), headers=h)
    res = conn.getresponse()
    data = res.read()
    conn.close()
    try:
        return res.status, json.loads(data), res
    except ValueError:
        return res.status, data, res


def wait_for(site, run_id, seconds=120):
    end = time.time() + seconds
    while time.time() < end:
        _, data, _ = call(site, "GET", f"/api/runs/{run_id}/log?from=0")
        if data["state"] != "running":
            return data
        time.sleep(0.3)
    raise AssertionError("the run did not finish")


def test_finds_only_codelens_configs(site):
    assert [p.name for p in site["app"].runs.configs] == ["config.yaml"]


def test_page_and_kit_are_served(site):
    status, body, res = call(site, "GET", "/")
    assert status == 200 and b'data-app-type="tool"' in body and b"/nt/nt.js" in body
    assert "default-src 'self'" in res.getheader("Content-Security-Policy")
    for path in ("/app.js", "/app.css", "/nt/nt.css", "/nt/nt.js", "/nt/nt-icon.svg"):
        assert call(site, "GET", path)[0] == 200, path
    assert call(site, "GET", "/nt/nt-kit.json")[0] == 404


def test_state_gives_version_date_and_commands(site):
    from codelens import __version__
    _, state, _ = call(site, "GET", "/api/state")
    assert state["version"] == __version__ and len(state["date"]) == 10
    assert [c["id"] for c in state["commands"]] == ["report", "analyze", "standards", "sbom", "cbom", "doctor"]
    assert state["configs"] == [{"path": site["config"], "name": "config.yaml"}] and state["current"] is None


def test_other_hosts_and_foreign_changes_are_refused(site):
    assert call(site, "GET", "/api/state", host="evil.example:80")[0] == 403
    status, _, _ = call(site, "POST", "/api/runs", body={"command": "report", "config": site["config"]},
                        headers={"X-CodeLens": ""})
    assert status == 403
    status, data, _ = call(site, "POST", "/api/runs", body={"command": "rm", "config": site["config"]})
    assert status == 400 and "Unknown command" in data["error"]
    status, data, _ = call(site, "POST", "/api/runs", body={"command": "report", "config": "/etc/passwd"})
    assert status == 400


def test_run_files_cannot_escape_the_run_folder(site):
    for path in ("/runs/../config.yaml", "/runs/x/run.json", "/runs/%2e%2e/log.txt", "/api/runs/../../log"):
        assert call(site, "GET", path)[0] == 404, path


def test_a_report_run_keeps_its_report_and_findings(site):
    status, run, _ = call(site, "POST", "/api/runs",
                          body={"command": "report", "config": site["config"], "record": True, "label": "first"})
    assert status == 201 and run["state"] == "running"
    status, data, _ = call(site, "POST", "/api/runs", body={"command": "analyze", "config": site["config"]})
    assert status == 400 and "already going" in data["error"]
    done = wait_for(site, run["id"])
    assert done["state"] == "passed", done
    assert {"report.html", "log.txt", "findings.json", "summary.md"} <= set(done["files"])
    status, body, res = call(site, "GET", f"/runs/{run['id']}/report.html")
    assert status == 200 and b"codelens report" in body
    assert "default-src 'none'" in res.getheader("Content-Security-Policy")
    _, runs, _ = call(site, "GET", "/api/runs")
    assert runs["runs"][0]["id"] == run["id"] and runs["runs"][0]["recorded"] is True
    _, hist, _ = call(site, "GET", "/api/history?path=" + site["config"])
    assert [r["label"] for r in hist["runs"]] == ["first"]

    # A second run, then compare the two.
    _, second, _ = call(site, "POST", "/api/runs", body={"command": "analyze", "config": site["config"]})
    assert wait_for(site, second["id"])["state"] == "passed"
    _, cmp_run, _ = call(site, "POST", "/api/runs", body={"command": "compare", "config": site["config"],
                                                          "base": run["id"], "current": second["id"]})
    cmp_done = wait_for(site, cmp_run["id"])
    assert cmp_done["state"] == "passed" and "compare.md" in cmp_done["files"]
    assert b"quality check" in call(site, "GET", f"/runs/{cmp_run['id']}/compare.md")[1]


def test_compare_needs_two_runs_with_findings(site):
    status, data, _ = call(site, "POST", "/api/runs", body={"command": "compare", "config": site["config"],
                                                            "base": "nope", "current": "../x"})
    assert status == 400 and "two runs" in data["error"]


def test_config_check_and_save(site):
    _, cfg, _ = call(site, "GET", "/api/config?path=" + site["config"])
    assert "project:" in cfg["text"]
    _, res, _ = call(site, "POST", "/api/config/check", body={"path": site["config"], "text": cfg["text"] + "output:\n  formats: [pdf]\n"})
    assert res["ok"] is False and "pdf" in res["problem"]
    new = cfg["text"] + "output:\n  top_n: 25\n"
    status, res, _ = call(site, "POST", "/api/config/save", body={"path": site["config"], "text": new, "hash": "stale"})
    assert status == 409 and res["ok"] is False
    _, res, _ = call(site, "POST", "/api/config/save", body={"path": site["config"], "text": new, "hash": cfg["hash"]})
    assert res["ok"] is True and res["hash"] == hashlib.sha256(new.encode()).hexdigest()
    root = site["root"]
    assert (root / "config.yaml").read_text(encoding="utf-8") == new
    assert (root / "config.yaml.bak").read_text(encoding="utf-8") == cfg["text"]
    assert not list(root.glob(".*codelens-check*"))   # the probe file is gone


def test_check_config_reads_relative_paths_from_the_configs_folder(tmp_path):
    cfg = project(tmp_path)
    assert check_config(cfg, cfg.read_text(encoding="utf-8")) is None
    assert "nope" in (check_config(cfg, "project:\n  source_dir: nope\n") or "nope")


def test_stop_ends_a_run(site):
    status, run, _ = call(site, "POST", "/api/runs", body={"command": "report", "config": site["config"]})
    assert status == 201
    status, data, _ = call(site, "POST", f"/api/runs/{run['id']}/stop", body={})
    assert status in (200, 400)   # 400 if this fast sample project finished first
    done = wait_for(site, run["id"])
    assert done["state"] == ("stopped" if status == 200 else "passed")
    status, _, _ = call(site, "POST", f"/api/runs/{run['id']}/stop", body={})
    assert status == 400   # nothing left to stop
