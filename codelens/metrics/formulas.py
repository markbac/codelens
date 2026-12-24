"""Metric formulas shared by the C and Python front ends."""

from __future__ import annotations

import math
from collections import Counter


def halstead(op_counts: Counter, opd_counts: Counter) -> dict:
    """Halstead measures from operator and operand counts."""
    n1 = len(op_counts)   # distinct operators
    n2 = len(opd_counts)  # distinct operands
    N1 = sum(op_counts.values())
    N2 = sum(opd_counts.values())
    n = n1 + n2
    N = N1 + N2
    if n < 2 or N == 0:
        return {"n1": n1, "n2": n2, "N1": N1, "N2": N2, "vocabulary": n, "length": N,
                "volume": 0.0, "difficulty": 0.0, "effort": 0.0, "bugs": 0.0}
    V = N * math.log2(n)
    D = (n1 / 2.0) * (N2 / max(n2, 1))
    return {"n1": n1, "n2": n2, "N1": N1, "N2": N2, "vocabulary": n, "length": N,
            "volume": V, "difficulty": D, "effort": D * V, "bugs": V / 3000.0}


def maintainability_index(volume: float, cc: int, loc: int) -> float:
    """Maintainability index without comments (MIwoc), scaled to 0..100."""
    if volume > 0 and loc > 1:
        return max(0.0, (171 - 5.2 * math.log(volume) - 0.23 * cc - 16.2 * math.log(loc)) * 100 / 171)
    return 100.0
