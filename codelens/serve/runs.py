"""
Runs started from `codelens serve`: each is an ordinary codelens command run in a child process from
the folder serve was started in, so it behaves exactly as it would on the command line. Its output
goes to a log, and its results are copied into a folder of its own under output/serve/runs/, so
reports from earlier runs stay readable after the next run overwrites output/reports/.

One run at a time: two analyses of the same project would fight over the same output folders.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# What a run can be. Each builds the codelens arguments from the run folder and the request; the
# list is fixed so the page can only start these commands.
COMMANDS = {
    "report": {
        "label": "Report",
        "about": "The full analysis, the HTML report, and CSV and JSON exports.",
    },
    "analyze": {
        "label": "Analyse only",
        "about": "The analysis and its findings, without the HTML report. Faster.",
    },
    "standards": {
        "label": "Standards",
        "about": "The compliance matrix for the coding standards enabled in the config.",
    },
    "sbom": {
        "label": "SBOM",
        "about": "A CycloneDX 1.6 software bill of materials from the source tree.",
    },
    "cbom": {
        "label": "CBOM",
        "about": "A CycloneDX 1.6 cryptography bill of materials: algorithms, libraries, keys.",
    },
    "doctor": {
        "label": "Check setup",
        "about": "Checks the config, libclang, the compiler and the project files, and says what to fix.",
    },
}
# Files a run folder may hold, and so the only ones served from it.
RUN_FILES = {
    "report.html": "text/html; charset=utf-8",
    "log.txt": "text/plain; charset=utf-8",
    "findings.json": "application/json",
    "summary.md": "text/plain; charset=utf-8",
    "standards.md": "text/plain; charset=utf-8",
    "sbom.cdx.json": "application/json",
    "cbom.cdx.json": "application/json",
    "compare.md": "text/plain; charset=utf-8",
}


class RunError(ValueError):
    """A request the page should be told about (bad input, or a run already going)."""


def in_workspace(path: Path, workspace: Path) -> Path:
    """An output path from load_config, which resolves output.* against the current folder,
    moved to `workspace`: the folder runs start in, where the child codelens writes them."""
    try:
        return workspace / Path(path).relative_to(Path.cwd().resolve())
    except ValueError:
        return Path(path)


def end_process_tree(process: subprocess.Popen | None) -> None:
    """Stop a run and the parser processes it started, not only the codelens process itself."""
    if process is None or process.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=15,
                           check=False)
        else:
            import signal
            os.killpg(process.pid, signal.SIGTERM)
    except (OSError, subprocess.SubprocessError):
        process.terminate()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _arguments(command: str, config: str, folder: Path, request: dict) -> list[str]:
    if command in ("report", "analyze"):
        args = [command, "--config", config, "--findings-json", str(folder / "findings.json"),
                "--markdown-summary", str(folder / "summary.md")]
        if request.get("record"):
            args.append("--record-run")
            label = str(request.get("label") or "").strip()
            if label:
                args += ["--run-label", label[:80]]
        return args
    if command == "standards":
        return ["standards", "report", "--config", config, "--output", str(folder / "standards.md")]
    if command in ("sbom", "cbom"):
        return [command, "--config", config, "--output", str(folder / f"{command}.cdx.json")]
    if command == "doctor":
        return ["doctor", "--config", config]
    raise RunError(f"Unknown command: {command}")


@dataclass
class Run:
    id: str
    folder: Path
    meta: dict
    process: subprocess.Popen | None = None
    stopped: bool = False
    done: threading.Event = field(default_factory=threading.Event)


class Runs:
    def __init__(self, workspace: Path, configs: list[Path]):
        self.workspace = workspace
        self.configs = configs
        self.root = workspace / "output" / "serve" / "runs"
        self._lock = threading.Lock()
        self.current: Run | None = None

    # -- listing ---------------------------------------------------------------------------
    def folder(self, run_id: str) -> Path | None:
        """The folder of a run, or None if run_id is not one (it is checked, never trusted)."""
        if not run_id or any(c not in "0123456789-abcdefghijklmnopqrstuvwxyz" for c in run_id):
            return None
        path = self.root / run_id
        return path if (path / "run.json").is_file() else None

    def meta(self, run_id: str) -> dict | None:
        folder = self.folder(run_id)
        if folder is None:
            return None
        try:
            meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if meta.get("state") == "running" and not (self.current and self.current.id == run_id):
            meta["state"] = "lost"     # serve was stopped while it ran
        meta["files"] = [name for name in RUN_FILES if (folder / name).is_file()]
        return meta

    def all(self) -> list[dict]:
        if not self.root.is_dir():
            return []
        runs = [self.meta(p.name) for p in self.root.iterdir() if p.is_dir()]
        return sorted((r for r in runs if r), key=lambda r: r["id"], reverse=True)

    # -- starting --------------------------------------------------------------------------
    def config_path(self, config: str) -> Path:
        for path in self.configs:
            if str(path) == config:
                return path
        raise RunError("That config is not one this page was started with.")

    def start(self, request: dict) -> dict:
        command = str(request.get("command") or "")
        if command != "compare" and command not in COMMANDS:
            raise RunError(f"Unknown command: {command}")
        config = self.config_path(str(request.get("config") or ""))
        with self._lock:
            if self.current and not self.current.done.is_set():
                raise RunError("A run is already going. Wait for it to finish, or stop it.")
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            run_id = f"{stamp}-{command}"
            n = 2
            while (self.root / run_id).exists():
                run_id = f"{stamp}-{command}-{n}"
                n += 1
            folder = self.root / run_id
            folder.mkdir(parents=True)
            if command == "compare":
                args, extra = self._compare_arguments(str(config), folder, request)
            else:
                args, extra = _arguments(command, str(config), folder, request), {}
            meta = {
                "id": run_id, "command": command, "label": COMMANDS.get(command, {}).get("label", "Compare"),
                "config": str(config), "run_label": str(request.get("label") or "").strip()[:80] or None,
                "recorded": bool(request.get("record")) and command in ("report", "analyze"),
                "started": _now(), "finished": None, "exit_code": None, "state": "running",
                "arguments": args, **extra,
            }
            self._write_meta(folder, meta)
            run = Run(run_id, folder, meta)
            self.current = run
        threading.Thread(target=self._run, args=(run, config), daemon=True).start()
        return self.meta(run_id) or meta

    def _compare_arguments(self, config: str, folder: Path, request: dict) -> tuple[list[str], dict]:
        base, current = self.folder(str(request.get("base") or "")), self.folder(str(request.get("current") or ""))
        if base is None or current is None or not (base / "findings.json").is_file() \
                or not (current / "findings.json").is_file():
            raise RunError("Pick two runs that have findings (Report or Analyse only runs).")
        args = ["compare", "--config", config, "--base", str(base / "findings.json"),
                "--current", str(current / "findings.json"), "--markdown", str(folder / "compare.md"),
                "--no-fail-on-new", "--base-label", base.name]
        return args, {"base": base.name, "current": current.name}

    def _write_meta(self, folder: Path, meta: dict) -> None:
        tmp = folder / "run.json.tmp"
        tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        os.replace(tmp, folder / "run.json")

    def _run(self, run: Run, config: Path) -> None:
        env = dict(os.environ, PYTHONIOENCODING="utf-8", NO_COLOR="1", COLUMNS="110", TERM="dumb")
        # The same codelens as this server, even when it is run from a checkout rather than installed.
        package_root = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = os.pathsep.join(p for p in (package_root, env.get("PYTHONPATH")) if p)
        log = run.folder / "log.txt"
        start = time.monotonic()
        try:
            with log.open("w", encoding="utf-8") as out:
                out.write("$ codelens " + " ".join(run.meta["arguments"]) + "\n\n")
                out.flush()
                run.process = subprocess.Popen(
                    [sys.executable, "-m", "codelens", *run.meta["arguments"]], cwd=self.workspace, env=env,
                    stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    start_new_session=os.name != "nt")
                code = run.process.wait()
        except OSError as exc:
            with log.open("a", encoding="utf-8") as out:
                out.write(f"\nCould not start codelens: {exc}\n")
            code = -1
        meta = run.meta
        meta["exit_code"] = code
        meta["finished"] = _now()
        meta["seconds"] = round(time.monotonic() - start, 1)
        meta["state"] = "stopped" if run.stopped else ("passed" if code == 0 else "failed")
        if meta["command"] == "report":
            self._keep_report(run.folder, config)
        self._write_meta(run.folder, meta)
        run.done.set()

    def _keep_report(self, folder: Path, config: Path) -> None:
        """Copy the report this run wrote, so it stays readable after the next run."""
        try:
            from codelens.config import load_config
            reports = in_workspace(load_config(config).output.reports_dir, self.workspace)
            source = reports / "codelens_report.html"
            started = datetime.fromisoformat(json.loads((folder / "run.json").read_text(encoding="utf-8"))["started"])
            if source.is_file() and source.stat().st_mtime >= started.timestamp() - 1:
                shutil.copyfile(source, folder / "report.html")
        except Exception:   # a missing report shows as no Report link; the log says why
            pass

    def stop(self, run_id: str) -> dict:
        run = self.current
        if not run or run.id != run_id or run.done.is_set():
            raise RunError("That run is not going.")
        run.stopped = True
        end_process_tree(run.process)
        return {"stopping": run_id}

    def log(self, run_id: str, start: int) -> dict:
        folder = self.folder(run_id)
        if folder is None:
            raise RunError("No such run.")
        path = folder / "log.txt"
        data = path.read_bytes() if path.is_file() else b""
        start = max(0, min(int(start), len(data)))
        meta = self.meta(run_id) or {}
        end = len(data)
        if meta.get("state") == "running" and b"\n" in data[start:]:
            end = data.rindex(b"\n") + 1    # whole lines only, so a character is never cut in two
        elif meta.get("state") == "running":
            end = start
        return {"text": data[start:end].decode("utf-8", errors="replace"), "next": end,
                "state": meta.get("state"), "exit_code": meta.get("exit_code"), "files": meta.get("files", [])}
