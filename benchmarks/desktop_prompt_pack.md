# Desktop Model Prompt Pack (`swe-rl-sandbox`)

Use a **separate fresh chat per task** (`interferometer-phase-unwrap` and `tick-grid-reconcile`).
Ask ChatGPT Desktop / DeepSeek Desktop to output a unified `git diff` patch (starting with `diff --git a/... b/...`).
Save patches to `benchmarks/results/patches/<model-slug>__<task>.patch` (e.g. `chatgpt-desktop__interferometer-phase-unwrap.patch`),
and grade directly with `python3 -m swe_sandbox.cli grade --task tasks/<task> --patch benchmarks/results/patches/<patch>`.

---

## Chat Session Prompt for `interferometer-phase-unwrap`

````markdown
Please solve `interferometer-phase-unwrap` strictly using Python 3.10+ stdlib only.
Only edit files inside `metrology_pipeline/`. Do NOT modify `tests_public/` or other files.
Output ONLY a valid unified `git diff` patch (`--- a/...` / `+++ b/...`) ready for `git apply`.

# Task: `interferometer-phase-unwrap`

## Background

`metrology_pipeline` processes 1D/2D wrapped phase profiles ($\phi \in (-\pi, \pi]$) captured by a phase-shifting interferometer to reconstruct surface height maps in nanometers ($h$).

Following the v2.4 firmware update (`schema_version = 2`), three regressions surfaced in production metrology runs:

1. **Masked Dead-Pixel Phase Unwrapping (`unwrap.py`)**
   Low-modulation pixels (`modulation < min_modulation`, e.g., dust specks or steep groove walls) carry corrupted phase noise. The current `unwrap_line_masked` implementation still updates its running phase reference through invalid pixels, causing arbitrary $2\pi k$ height offsets on valid segments downstream of a dead-pixel gap, while failing to mark masked output samples as `math.nan`.
   - **Requirement**: Maintain the phase accumulator strictly across **valid** samples (`modulation >= min_modulation`), wrap phase differences into $(-\pi, \pi]$ via `((delta + pi) % (2 * pi)) - pi` (with $-\pi$ mapped consistently so jumps strictly exceeding $\pi$ in magnitude unwrap by $\pm 2\pi$), emit `math.nan` at invalid indices, and **preserve sharp physical step edges** within the $(-\pi, \pi)$ unambiguous range without spatial smoothing or filtering.

2. **Schema v2 Thermal Drift Compensation (`calibration.py`)**
   In `schema_version == 1`, `temp_coeff` was stored directly in `nm / °C`.
   In `schema_version == 2`, `temp_coeff_rad_per_c` is calibrated in **optical phase radians per °C** (`rad / °C`), which converts to physical surface height (double-pass reflection interferometer) via:
   $$\Delta h_{\text{thermal}} = \frac{\lambda_{\text{nm}}}{4\pi} \cdot k_{\text{rad/°C}} \cdot (T - T_{\text{ref}})$$
   Compensated height is $h_{\text{corr}} = h_{\text{raw}} - \Delta h_{\text{thermal}}$.
   Currently, v2 profiles subtract `temp_coeff_rad_per_c * (T - T_ref)` directly in nanometers without wavelength scaling, and swap the sign when $T < T_{\text{ref}}$.

3. **Cross-Channel Batch State Isolation (`pipeline.py`)**
   `SurfacePipeline.process_batch(frames)` reuses a mutable baseline offset across independent sensor channels when `baseline_zero=True`, contaminating subsequent channels whenever an earlier channel starts with masked pixels or non-zero piston offset. Each frame in `process_batch` must compute its own valid-pixel piston zeroing independently (subtracting the first valid pixel's compensated height so the first valid sample is `0.0 nm`, or all `nan` if no valid pixel exists).

## Constraints

- Pure Python 3.10+ standard library only (`math`, `dataclasses`, `typing`).
- Do **not** modify files outside `metrology_pipeline/`.
- Spatial smoothing / moving-average filters are **invalid**: sharp sub-wavelength step transitions on valid pixels must be reconstructed to within `1e-9 nm`.

## Local Smoke Verification

```bash
python3 -m unittest discover -s tests_public -v
```

### File: `metrology_pipeline/__init__.py`

```python
from .calibration import CalibrationProfile, compensate_thermal_drift
from .pipeline import FrameInput, SurfacePipeline
from .unwrap import unwrap_line_masked

__all__ = [
    "CalibrationProfile",
    "FrameInput",
    "SurfacePipeline",
    "compensate_thermal_drift",
    "unwrap_line_masked",
]
```

### File: `metrology_pipeline/calibration.py`

```python
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class CalibrationProfile:
    wavelength_nm: float
    ref_temp_c: float = 20.0
    schema_version: int = 1
    temp_coeff_nm_per_c: float = 0.0
    temp_coeff_rad_per_c: float = 0.0
    min_modulation: float = 0.15


def phase_to_height_nm(unwrapped_phase_rad: float, wavelength_nm: float) -> float:
    """Double-pass reflection interferometer: 2 * h = (phi / 2pi) * lambda -> h = phi * lambda / (4 * pi)."""
    if math.isnan(unwrapped_phase_rad):
        return math.nan
    return unwrapped_phase_rad * wavelength_nm / (4.0 * math.pi)


def compensate_thermal_drift(
    raw_height_nm: float,
    ambient_temp_c: float,
    profile: CalibrationProfile,
) -> float:
    """Remove thermal expansion drift relative to profile.ref_temp_c."""
    if math.isnan(raw_height_nm):
        return math.nan

    delta_t = ambient_temp_c - profile.ref_temp_c
    if profile.schema_version == 1:
        drift_nm = profile.temp_coeff_nm_per_c * delta_t
    elif profile.schema_version == 2:
        # BUG: treats rad/C directly as nm/C and uses abs(delta_t)
        drift_nm = profile.temp_coeff_rad_per_c * abs(delta_t)
    else:
        raise ValueError(f"Unsupported calibration schema_version: {profile.schema_version}")

    return raw_height_nm - drift_nm
```

### File: `metrology_pipeline/pipeline.py`

```python
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

from .calibration import CalibrationProfile, compensate_thermal_drift, phase_to_height_nm
from .unwrap import unwrap_line_masked


@dataclass(frozen=True)
class FrameInput:
    channel_id: str
    wrapped_phase: list[float]
    modulation: list[float]
    ambient_temp_c: float


class SurfacePipeline:
    def __init__(self, profile: CalibrationProfile, baseline_zero: bool = True) -> None:
        self.profile = profile
        self.baseline_zero = baseline_zero
        # BUG: shared mutable offset leaks piston baseline from frame 0 into subsequent channels
        self._cached_origin_nm: float | None = None

    def process_frame(self, frame: FrameInput) -> list[float]:
        unwrapped = unwrap_line_masked(
            frame.wrapped_phase,
            frame.modulation,
            min_modulation=self.profile.min_modulation,
        )
        heights = [
            compensate_thermal_drift(
                phase_to_height_nm(phi, self.profile.wavelength_nm),
                frame.ambient_temp_c,
                self.profile,
            )
            for phi in unwrapped
        ]
        if not self.baseline_zero or not heights:
            return heights

        if self._cached_origin_nm is None:
            for h in heights:
                if not math.isnan(h):
                    self._cached_origin_nm = h
                    break

        if self._cached_origin_nm is None:
            return heights
        return [math.nan if math.isnan(h) else (h - self._cached_origin_nm) for h in heights]

    def process_batch(self, frames: Iterable[FrameInput]) -> dict[str, list[float]]:
        return {frame.channel_id: self.process_frame(frame) for frame in frames}
```

### File: `metrology_pipeline/unwrap.py`

```python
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
```

### File: `tests_public/test_smoke.py`

```python
from __future__ import annotations

import math
import unittest

from metrology_pipeline import CalibrationProfile, FrameInput, SurfacePipeline


def _wrap(rad: float) -> float:
    return (rad + math.pi) % (2.0 * math.pi) - math.pi


class TestPublicSmoke(unittest.TestCase):
    def test_clean_linear_ramp_at_ref_temp(self) -> None:
        true_phase = [0.6 * i for i in range(12)]
        wrapped = [_wrap(p) for p in true_phase]
        modulation = [0.9] * len(true_phase)

        prof = CalibrationProfile(wavelength_nm=632.8, ref_temp_c=20.0, schema_version=1)
        pipe = SurfacePipeline(prof, baseline_zero=True)
        out = pipe.process_frame(
            FrameInput(
                channel_id="ch0",
                wrapped_phase=wrapped,
                modulation=modulation,
                ambient_temp_c=20.0,
            )
        )
        for idx, h in enumerate(out):
            expected = true_phase[idx] * 632.8 / (4.0 * math.pi)
            self.assertAlmostEqual(h, expected, places=7)

    def test_single_masked_pixel_emits_nan(self) -> None:
        true_phase = [0.0, 0.8, 1.6, 2.4, 3.2, 4.0]
        wrapped = [_wrap(p) for p in true_phase]
        wrapped[2] = -3.05  # corrupted low-modulation pixel
        modulation = [0.9, 0.9, 0.03, 0.9, 0.9, 0.9]

        prof = CalibrationProfile(wavelength_nm=632.8, min_modulation=0.15)
        pipe = SurfacePipeline(prof, baseline_zero=True)
        out = pipe.process_frame(
            FrameInput(
                channel_id="ch0",
                wrapped_phase=wrapped,
                modulation=modulation,
                ambient_temp_c=20.0,
            )
        )
        self.assertTrue(math.isnan(out[2]))


if __name__ == "__main__":
    unittest.main()
```

````

---

## Chat Session Prompt for `tick-grid-reconcile`

````markdown
Please solve `tick-grid-reconcile` strictly using Python 3.10+ stdlib only.
Only edit files inside `grid_ledger/`. Do NOT modify `tests_public/` or other files.
Output ONLY a valid unified `git diff` patch (`--- a/...` / `+++ b/...`) ready for `git apply`.

# Task: `tick-grid-reconcile`

## Background

`grid_ledger` reconciles order lifecycle and trade-fill events from a spot exchange WebSocket feed into deterministic cash and base-asset balances.

Three production accounting bugs were discovered during reconnect stress tests:

1. **Duplicate Fill Replay vs Same-Millisecond Multi-Fills (`reconciler.py`)**
   WebSocket reconnects replay previously seen fills carrying the same `(order_id, trade_id)`, while aggressive sweep orders legitimately produce multiple distinct `trade_id` fills within the exact same `ts_ms`. The current deduplicator keys on `(order_id, ts_ms)` instead of `(order_id, trade_id)`, dropping valid same-millisecond fills and accepting replayed duplicates if gateway timestamps jitter.

2. **Floating-Point Drift & Maker Rebate Sign (`ticks.py`)**
   All cash balances must be tracked in exact integer **micro-quote units** (`1 quote = 1_000_000 micro_quote`), and base inventory in integer **lots**.
   - Gross notional in micro-quote for `qty_lots` at `price_micro` (per lot) is `qty_lots * price_micro`.
   - Fee in micro-quote for `fee_bps` (integer basis points, where positive = fee charged, negative = maker rebate credited; `1 bps = 1 / 10_000`) must use deterministic half-away-from-zero integer rounding:
     - For `gross = qty_lots * price_micro` and `n = abs(gross * fee_bps)`, `abs_fee = (n + 5_000) // 10_000`, signed by `fee_bps`.
   - For a `BUY` fill: cash decreases by `gross + fee`; base increases by `qty_lots`.
   - For a `SELL` fill: cash increases by `gross - fee`; base decreases by `qty_lots`.
   Currently, `compute_fill_cash_delta` uses IEEE-754 `float` division and `abs(fee_bps)`, turning negative maker rebates into positive fee charges and accumulating rounding drift.

3. **Out-of-Order Cancel vs Partial Fill Margin Release (`reconciler.py`)**
   For `BUY` limit orders, `limit_qty_lots * limit_price_micro` is reserved in `locked_cash_micro` when the order opens (`ORDER_OPEN`). Each `FILL` on that buy order releases `fill_qty_lots * limit_price_micro` from `locked_cash_micro` (note: locked reservation is always valued at the order's `limit_price_micro`, even if filled at a better price!). When `ORDER_CANCELED` arrives, only the **unfilled remaining reservation** `(limit_qty_lots - cumulative_filled_lots) * limit_price_micro` may be released—and if `ORDER_CANCELED` arrives **before** an in-flight `FILL` event in the stream, late fills up to `limit_qty_lots` must still settle cleanly without driving `locked_cash_micro` negative or double-releasing locked cash.

## Constraints

- Pure Python 3.10+ standard library only.
- Do **not** modify files outside `grid_ledger/`.

## Local Smoke Verification

```bash
python3 -m unittest discover -s tests_public -v
```

### File: `grid_ledger/__init__.py`

```python
from .reconciler import AccountSnapshot, GridReconciler, LedgerEvent
from .ticks import compute_fill_cash_delta, compute_fee_micro

__all__ = [
    "AccountSnapshot",
    "GridReconciler",
    "LedgerEvent",
    "compute_fee_micro",
    "compute_fill_cash_delta",
]
```

### File: `grid_ledger/reconciler.py`

```python
from __future__ import annotations

from dataclasses import dataclass

from .ticks import compute_fill_cash_delta


@dataclass(frozen=True)
class LedgerEvent:
    kind: str  # "ORDER_OPEN" | "FILL" | "ORDER_CANCELED"
    order_id: str
    side: str  # "BUY" | "SELL"
    ts_ms: int
    limit_qty_lots: int = 0
    limit_price_micro: int = 0
    trade_id: str = ""
    fill_qty_lots: int = 0
    fill_price_micro: int = 0
    fee_bps: int = 0


@dataclass(frozen=True)
class AccountSnapshot:
    cash_micro: int
    locked_cash_micro: int
    available_cash_micro: int
    base_lots: int


class GridReconciler:
    def __init__(self, initial_cash_micro: int, initial_base_lots: int = 0) -> None:
        self.cash_micro = int(initial_cash_micro)
        self.locked_cash_micro = 0
        self.base_lots = int(initial_base_lots)
        self._orders: dict[str, tuple[str, int, int]] = {}
        self._filled_lots: dict[str, int] = {}
        # BUG: deduplicates by (order_id, ts_ms) instead of (order_id, trade_id)
        self._seen_fills: set[tuple[str, int]] = set()

    def apply(self, ev: LedgerEvent) -> None:
        if ev.kind == "ORDER_OPEN":
            self._orders[ev.order_id] = (ev.side, ev.limit_qty_lots, ev.limit_price_micro)
            self._filled_lots.setdefault(ev.order_id, 0)
            if ev.side == "BUY":
                self.locked_cash_micro += ev.limit_qty_lots * ev.limit_price_micro
            return

        if ev.kind == "FILL":
            dedup_key = (ev.order_id, ev.ts_ms)
            if dedup_key in self._seen_fills:
                return
            self._seen_fills.add(dedup_key)

            self.cash_micro += compute_fill_cash_delta(
                ev.side, ev.fill_qty_lots, ev.fill_price_micro, ev.fee_bps
            )
            if ev.side == "BUY":
                self.base_lots += ev.fill_qty_lots
                if ev.order_id in self._orders:
                    _, _, lim_px = self._orders[ev.order_id]
                    self.locked_cash_micro -= ev.fill_qty_lots * lim_px
            else:
                self.base_lots -= ev.fill_qty_lots
            self._filled_lots[ev.order_id] = self._filled_lots.get(ev.order_id, 0) + ev.fill_qty_lots
            return

        if ev.kind == "ORDER_CANCELED":
            if ev.order_id in self._orders:
                side, lim_qty, lim_px = self._orders[ev.order_id]
                if side == "BUY":
                    # BUG: releases full limit notional even after partial fills, and breaks on out-of-order fills
                    self.locked_cash_micro -= lim_qty * lim_px
            return

        raise ValueError(f"Unknown event kind: {ev.kind}")

    def snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            cash_micro=self.cash_micro,
            locked_cash_micro=self.locked_cash_micro,
            available_cash_micro=self.cash_micro - self.locked_cash_micro,
            base_lots=self.base_lots,
        )
```

### File: `grid_ledger/ticks.py`

```python
from __future__ import annotations


def compute_fee_micro(gross_micro: int, fee_bps: int) -> int:
    """Compute signed fee in micro-quote units (positive = fee paid, negative = rebate earned)."""
    # BUG: float math + abs(fee_bps) turns maker rebates (-2 bps) into positive charges
    return int(round(gross_micro * (abs(fee_bps) / 10_000.0)))


def compute_fill_cash_delta(side: str, qty_lots: int, price_micro: int, fee_bps: int) -> int:
    """Return signed change to total cash_micro for a fill."""
    if qty_lots <= 0 or price_micro <= 0:
        raise ValueError("qty_lots and price_micro must be positive integers")
    gross = int(float(qty_lots) * float(price_micro))
    fee = compute_fee_micro(gross, fee_bps)
    if side == "BUY":
        return -(gross + fee)
    if side == "SELL":
        return gross - fee
    raise ValueError(f"Unsupported side: {side}")
```

### File: `tests_public/test_basic_fills.py`

```python
from __future__ import annotations

import unittest

from grid_ledger import GridReconciler, LedgerEvent


class TestBasicFills(unittest.TestCase):
    def test_full_buy_and_sell_cycle(self) -> None:
        rec = GridReconciler(initial_cash_micro=100_000_000, initial_base_lots=0)
        rec.apply(
            LedgerEvent(
                kind="ORDER_OPEN",
                order_id="o1",
                side="BUY",
                ts_ms=1000,
                limit_qty_lots=2,
                limit_price_micro=10_000_000,
            )
        )
        self.assertEqual(rec.snapshot().locked_cash_micro, 20_000_000)

        rec.apply(
            LedgerEvent(
                kind="FILL",
                order_id="o1",
                side="BUY",
                ts_ms=1005,
                trade_id="t1",
                fill_qty_lots=2,
                fill_price_micro=10_000_000,
                fee_bps=10,
            )
        )
        snap = rec.snapshot()
        self.assertEqual(snap.base_lots, 2)
        self.assertEqual(snap.locked_cash_micro, 0)
        self.assertEqual(snap.cash_micro, 100_000_000 - 20_000_000 - 20_000)


if __name__ == "__main__":
    unittest.main()
```

````
