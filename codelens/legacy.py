"""Names from before CodeLens was renamed from FWLens, still accepted on input.

Configs, baselines, findings files, deviation, triage and recategorisation files, inline
comments and run history written by FWLens keep working: the old standard ids
(``fwlens``, ``fwlens-cstd``, ``fwlens-hides``) and finding ids that contain them are mapped to
the new ids when they are read. Output always uses the new names.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

#: Old standard id -> new standard id.
STANDARD_IDS = {
    "fwlens": "codelens",
    "fwlens-cstd": "codelens-cstd",
    "fwlens-hides": "codelens-hides",
}

_warned: set[str] = set()


def _warn_once(old: str, new: str) -> None:
    if old not in _warned:
        _warned.add(old)
        logger.warning("'%s' is the old FWLens name; use '%s' instead. The old name will be removed in a later release.",
                       old, new)


def standard_id(value: str) -> str:
    """The current id for a standard id, mapping the FWLens ids to the CodeLens ones."""
    new = STANDARD_IDS.get(value)
    if new is None:
        return value
    _warn_once(value, new)
    return new


def rule_key(value: str) -> str:
    """Map ``fwlens-cstd:tabs`` to ``codelens-cstd:tabs``; other values are returned unchanged."""
    std, sep, rest = value.partition(":")
    if sep and std in STANDARD_IDS:
        return f"{STANDARD_IDS[std]}:{rest}"
    return value


def finding_id(value: str) -> str:
    """Map a finding id (``file:function:metric``) whose metric is an FWLens rule key to the new key.

    The metric is the last two ``:``-separated parts (``standard:rule``) for a standards finding.
    """
    for old, new in STANDARD_IDS.items():
        marker = f":{old}:"
        index = value.rfind(marker)
        if index != -1 and ":" not in value[index + len(marker):]:
            return f"{value[:index]}:{new}:{value[index + len(marker):]}"
        if value.startswith(f"{old}:") and value.count(":") == 1:
            return f"{new}:{value[len(old) + 1:]}"
    return value


def migrate_entry(entry: dict) -> dict:
    """A baseline or findings entry with the FWLens metric and id mapped to the new names."""
    metric = entry.get("metric")
    if not isinstance(metric, str):
        return entry
    new_metric = rule_key(metric)
    if new_metric == metric:
        return entry
    new = dict(entry)
    new["metric"] = new_metric
    old_id = entry.get("id")
    if isinstance(old_id, str):
        new["id"] = (old_id[: -len(metric)] + new_metric) if old_id.endswith(metric) else finding_id(old_id)
    return new
