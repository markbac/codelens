"""The codes the installed ruff and pylint know, so a standard's tool_map never asks a tool for a
code it does not have. ruff's preview and removed rules are left out: they cannot be selected
without preview mode, and a standard must not depend on them."""

from __future__ import annotations

import json
import re
from pathlib import Path

from codelens.lint import tools

_MEMO: dict[tuple[str, str], set[str]] = {}
_PYLINT_ID = re.compile(r"^:[a-z0-9-]+ \(([CRWEFI][0-9]{4})\)", re.MULTILINE)


def _ruff_codes(out: str) -> set[str]:
    codes = set()
    for r in json.loads(out):
        status = r.get("status") or {}
        if r.get("code") and not r.get("preview") and "Removed" not in status and "Deprecated" not in status:
            codes.add(r["code"])
    return codes


def _list(tool: str) -> set[str] | None:
    args = ("rule", "--all", "--output-format", "json") if tool == "ruff" else ("--list-msgs",)
    try:
        proc = tools.subprocess.run(tools.tool_command(tool, *args), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", check=False, timeout=120)
        if proc.returncode != 0:
            return None
        return _ruff_codes(proc.stdout) if tool == "ruff" else set(_PYLINT_ID.findall(proc.stdout))
    except (OSError, ValueError, tools.subprocess.TimeoutExpired):
        return None


def known_codes(tool: str, cache_dir: str | Path | None = None) -> set[str] | None:
    """The tool's selectable codes, or None when the tool is missing or cannot list them.
    Cached per tool version, in memory and (with cache_dir) on disk."""
    if not tools.available(tool):
        return None
    from codelens.lint import _tool_version
    version = _tool_version(tool) or "unknown"
    key = (tool, version)
    if key in _MEMO:
        return _MEMO[key]
    cache = Path(cache_dir) / f"catalogue-{tool}-{re.sub(r'[^A-Za-z0-9.]', '_', version)}.json" if cache_dir else None
    codes: set[str] | None = None
    if cache is not None and cache.is_file():
        try:
            codes = set(json.loads(cache.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            codes = None
    if codes is None:
        codes = _list(tool)
        if codes is None:
            return None
        if cache is not None:
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(sorted(codes)), encoding="utf-8")
            except OSError:
                pass
    _MEMO[key] = codes
    return codes
