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
