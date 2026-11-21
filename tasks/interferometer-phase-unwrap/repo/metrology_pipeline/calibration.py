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
