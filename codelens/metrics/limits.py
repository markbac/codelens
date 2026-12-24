"""Thresholds for displays: the same per-language limits as the breach gate (thresholds_for)."""

from __future__ import annotations

from codelens.config import ThresholdConfig, thresholds_for


def display_thresholds(config, functions) -> ThresholdConfig:
    """The limits to label a summary with: Python's when every function is Python, else the base
    (C) thresholds. Counts still judge each function by its own language (breach_count)."""
    langs = {getattr(f, "language", "c") for f in functions}
    return thresholds_for(config, "python") if langs == {"python"} else config.thresholds


def limit_for(config, func, key: str):
    """The threshold `key` for one function, by its language."""
    return getattr(thresholds_for(config, getattr(func, "language", "c")), key)


def over(config, func, attr: str, key: str) -> bool:
    return getattr(func, attr) > limit_for(config, func, key)


def breach_count(config, functions, attr: str, key: str) -> int:
    """How many functions exceed their own language's `key` threshold on metric `attr`."""
    return sum(1 for f in functions if over(config, f, attr, key))
