"""
`codelens serve`: a small web page, on this computer only, for running codelens and reading its
results. Standard library only. It listens on 127.0.0.1 and refuses requests that name another
host (so a web page elsewhere cannot reach it through DNS tricks), and every change must carry
an X-CodeLens header, which a page on another site cannot add without asking first.

It runs the same commands as the command line (see runs.py) and never replaces it or CI.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import threading
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from codelens import __version__
from codelens.serve.runs import COMMANDS, RUN_FILES, RunError, Runs, end_process_tree, in_workspace

HERE = Path(__file__).parent
WEB = HERE / "web"
KIT = HERE.parent / "output" / "nt"
STATIC = {
    "/": (WEB / "index.html", "text/html; charset=utf-8"),
    "/app.js": (WEB / "app.js", "text/javascript; charset=utf-8"),
    "/app.css": (WEB / "app.css", "text/css; charset=utf-8"),
    "/nt/nt.css": (KIT / "nt.css", "text/css; charset=utf-8"),
    "/nt/nt.js": (KIT / "nt.js", "text/javascript; charset=utf-8"),
    "/nt/nt-icon.svg": (KIT / "nt-icon.svg", "image/svg+xml"),
}
MAX_BODY = 2 * 1024 * 1024


def find_configs(workspace: Path) -> list[Path]:
    """The codelens configs in the folder: YAML files at its top level with a `project:` section."""
    found = []
    for path in sorted(workspace.glob("*.y*ml")):
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            continue
        if any(line.startswith("project:") for line in head.splitlines()):
            found.append(path)
    return found


def version_date() -> str:
    """The date of this codelens: its last commit's in a git checkout, else when it was installed."""
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", "."], cwd=HERE.parent, capture_output=True,
                             text=True, timeout=3, check=False).stdout.strip()
        if out:
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    return date.fromtimestamp((HERE.parent / "__init__.py").stat().st_mtime).isoformat()


def check_config(path: Path, text: str) -> str | None:
    """None when `text` is a valid config for `path`, else the reason. It is checked as a file
    beside the real one, so its relative paths mean the same."""
    from codelens.config import ConfigError, load_config
    probe = path.with_name(f".{path.stem}.codelens-check{path.suffix}")
    try:
        probe.write_text(text, encoding="utf-8")
        load_config(probe)
        return None
    except ConfigError as exc:
        return str(exc).replace(probe.name, path.name)
    except Exception as exc:   # YAML errors and the like
        return f"{type(exc).__name__}: {exc}".replace(probe.name, path.name)
    finally:
        probe.unlink(missing_ok=True)


def history(path: Path, workspace: Path) -> dict:
    from codelens.config import load_config
    from codelens.history_db import HistoryError, recent_runs
    try:
        db = load_config(path).output.db_path
    except Exception as exc:
        return {"error": f"The config could not be read: {exc}", "runs": []}
    db = in_workspace(db, workspace)
    try:
        return {"db": str(db), "runs": recent_runs(db, limit=60)}
    except HistoryError as exc:
        return {"db": str(db), "error": str(exc), "runs": []}


class App:
    def __init__(self, workspace: Path, configs: list[Path], port: int):
        self.workspace = workspace
        self.port = port
        self.runs = Runs(workspace, configs)
        self.date = version_date()
        self.save_lock = threading.Lock()

    def state(self) -> dict:
        current = self.runs.current
        return {
            "version": __version__, "date": self.date, "workspace": str(self.workspace),
            "configs": [{"path": str(p), "name": p.name} for p in self.runs.configs],
            "commands": [{"id": k, **v} for k, v in COMMANDS.items()],
            "current": current.id if current and not current.done.is_set() else None,
        }


class Handler(BaseHTTPRequestHandler):
    app: App
    server_version = "codelens-serve"

    def log_message(self, fmt, *args):   # quiet: the page shows what matters
        pass

    # -- helpers ---------------------------------------------------------------------------
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in {f"127.0.0.1:{self.app.port}", f"localhost:{self.app.port}"}

    def _send(self, status: int, body: bytes, ctype: str, cache: str = "no-store", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, status: int = 200):
        self._send(status, json.dumps(data).encode("utf-8"), "application/json")

    def _error(self, status: int, message: str):
        self._json({"error": message}, status)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise RunError("That is too large.")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise RunError("Expected a JSON object.")
        return data

    # -- GET ---------------------------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "Open this page as http://127.0.0.1 or http://localhost.")
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        if path in STATIC:
            file, ctype = STATIC[path]
            csp = {"Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
                                              "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}
            return self._send(200, file.read_bytes(), ctype, extra=csp if path == "/" else None)
        app = self.app
        if path == "/api/state":
            return self._json(app.state())
        if path == "/api/runs":
            return self._json({"runs": app.runs.all()})
        if path.startswith("/api/runs/") and path.endswith("/log"):
            try:
                return self._json(app.runs.log(path.split("/")[3], int((query.get("from") or ["0"])[0])))
            except (RunError, ValueError) as exc:
                return self._error(404, str(exc))
        if path == "/api/config" or path == "/api/history":
            try:
                config = app.runs.config_path((query.get("path") or [""])[0])
            except RunError as exc:
                return self._error(404, str(exc))
            if path == "/api/history":
                return self._json(history(config, app.workspace))
            text = config.read_text(encoding="utf-8", errors="replace")
            return self._json({"path": str(config), "text": text, "hash": hashlib.sha256(text.encode()).hexdigest()})
        if path.startswith("/runs/"):
            parts = path.split("/")
            folder = app.runs.folder(parts[2]) if len(parts) == 4 else None
            if folder is None or parts[3] not in RUN_FILES or not (folder / parts[3]).is_file():
                return self._error(404, "Not found.")
            # A report is the reader's own page; it may run its own scripts but reach nothing else.
            extra = {"Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                                                "style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"}
            return self._send(200, (folder / parts[3]).read_bytes(), RUN_FILES[parts[3]], extra=extra)
        return self._error(404, "Not found.")

    # -- POST --------------------------------------------------------------------------------
    def do_POST(self):
        if not self._host_ok():
            return self._error(403, "Open this page as http://127.0.0.1 or http://localhost.")
        if "1" not in (self.headers.get("X-CodeLens"), self.headers.get("X-FWLens")) or "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._error(403, "Changes are only accepted from the codelens page.")
        app = self.app
        path = urlparse(self.path).path
        try:
            body = self._body()
            if path == "/api/runs":
                return self._json(app.runs.start(body), 201)
            if path.startswith("/api/runs/") and path.endswith("/stop"):
                return self._json(app.runs.stop(path.split("/")[3]))
            if path in ("/api/config/check", "/api/config/save"):
                config = app.runs.config_path(str(body.get("path") or ""))
                text = str(body.get("text") or "")
                problem = check_config(config, text)
                if path == "/api/config/check" or problem:
                    return self._json({"ok": problem is None, "problem": problem})
                with app.save_lock:
                    now = config.read_text(encoding="utf-8", errors="replace")
                    if hashlib.sha256(now.encode()).hexdigest() != body.get("hash"):
                        return self._json({"ok": False, "problem": f"{config.name} was changed since you opened "
                                                                  "it. Reload it, then make your change again."}, 409)
                    backup = config.with_name(config.name + ".bak")
                    backup.write_text(now, encoding="utf-8")
                    tmp = config.with_name(f".{config.name}.tmp")
                    tmp.write_text(text, encoding="utf-8", newline="")
                    os.replace(tmp, config)
                return self._json({"ok": True, "backup": backup.name,
                                   "hash": hashlib.sha256(text.encode()).hexdigest()})
        except RunError as exc:
            return self._error(400, str(exc))
        except ValueError:
            return self._error(400, "That request could not be read.")
        return self._error(404, "Not found.")


class _Server(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR lets a second server take a port another is already using, so a
    # busy port would not be reported; there, refuse to share it instead.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(workspace: Path, configs: list[Path], host: str = "127.0.0.1", port: int = 8790,
          open_browser: bool = True) -> None:
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("codelens serve listens on this computer only (127.0.0.1).")
    app = App(workspace, configs, port)
    handler = type("BoundHandler", (Handler,), {"app": app})
    httpd = _Server(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"codelens {__version__}: open {url}  (Ctrl+C to stop)", flush=True)
    print(f"Folder: {workspace}", flush=True)
    print("Configs: " + (", ".join(p.name for p in configs) or "none found; add one with: codelens init"), flush=True)
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        current = app.runs.current
        if current and current.process and current.process.poll() is None:
            current.stopped = True
            end_process_tree(current.process)
