from __future__ import annotations

import math
from typing import Sequence


def _wrap_to_pi(delta: float) -> float:
    wrapped = (delta + math.pi) % (2.0 * math.pi) - math.pi
    if wrapped == -math.pi and delta > 0:
        return math.pi
    return wrapped


def unwrap_line_masked(
    wrapped_phase: Sequence[float],
    modulation: Sequence[float],
    min_modulation: float = 0.15,
) -> list[float]:
    """Unwrap 1D wrapped phase (radians) while ignoring low-modulation dead pixels."""
    if len(wrapped_phase) != len(modulation):
        raise ValueError("wrapped_phase and modulation must have identical length")
    if not wrapped_phase:
        return []

    # BUG: advances prev_wrapped and accumulator even on low-modulation noise pixels,
    # and emits noisy numeric values instead of math.nan at invalid indices.
    out: list[float] = []
    acc = float(wrapped_phase[0])
    prev = float(wrapped_phase[0])
    out.append(acc)

    for idx in range(1, len(wrapped_phase)):
        phi = float(wrapped_phase[idx])
        delta = _wrap_to_pi(phi - prev)
        acc += delta
        prev = phi
        if modulation[idx] < min_modulation:
            out.append(acc)
        else:
            out.append(acc)

    return out
