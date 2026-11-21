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
