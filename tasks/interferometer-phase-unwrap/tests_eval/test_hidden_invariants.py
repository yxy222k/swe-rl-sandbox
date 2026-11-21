from __future__ import annotations

import math
import random
import unittest

from metrology_pipeline import (
    CalibrationProfile,
    FrameInput,
    SurfacePipeline,
    compensate_thermal_drift,
    unwrap_line_masked,
)


def _wrap(rad: float) -> float:
    return (rad + math.pi) % (2.0 * math.pi) - math.pi


class TestHiddenMetrologyInvariants(unittest.TestCase):
    def test_leading_and_multi_pixel_dead_zones_preserve_sheet(self) -> None:
        # Starts with two invalid dust pixels, followed by continuous ramp across > 4*pi,
        # interrupted by a 4-pixel dead groove containing wild phase flips.
        true_phase = [0.0, 0.0] + [1.2 + 0.75 * k for k in range(18)]
        wrapped = [_wrap(p) for p in true_phase]
        mod = [0.92] * len(true_phase)

        for bad_idx, wild in [(0, 2.95), (1, -2.85), (7, 3.11), (8, -3.12), (9, 2.99), (10, -3.05)]:
            wrapped[bad_idx] = wild
            mod[bad_idx] = 0.04

        # Note: jump across gap from idx=6 (1.2 + 4*0.75 = 4.2) to idx=11:
        # Wait: let gap span a < pi true phase change so physical sheet is unambiguous!
        true_phase_small_gap = [0.0, 0.0] + [1.2 + 0.42 * k for k in range(18)]
        # Across idx 6 -> idx 11, delta = 5 * 0.42 = 2.10 rad (< pi), unambiguous!
        wrapped = [_wrap(p) for p in true_phase_small_gap]
        for bad_idx, wild in [(0, 2.95), (1, -2.85), (7, 3.11), (8, -3.12), (9, 2.99), (10, -3.05)]:
            wrapped[bad_idx] = wild
            mod[bad_idx] = 0.04

        unwrapped = unwrap_line_masked(wrapped, mod, min_modulation=0.15)
        self.assertTrue(math.isnan(unwrapped[0]))
        self.assertTrue(math.isnan(unwrapped[1]))
        for idx in (7, 8, 9, 10):
            self.assertTrue(math.isnan(unwrapped[idx]))

        origin_shift = unwrapped[2] - true_phase_small_gap[2]
        for idx in range(2, len(true_phase_small_gap)):
            if idx in (7, 8, 9, 10):
                continue
            self.assertAlmostEqual(unwrapped[idx] - origin_shift, true_phase_small_gap[idx], places=9)

    def test_sharp_step_edge_not_blurred_by_smoothing_shortcuts(self) -> None:
        # Instantaneous 2.4 rad step height transition between pixel 9 and 10.
        # Any spatial moving-average or median smoothing shortcut will smear pixels 8..11.
        true_phase = [0.2] * 10 + [2.6] * 10 + [5.0] * 10
        wrapped = [_wrap(p) for p in true_phase]
        mod = [0.95] * len(true_phase)

        prof = CalibrationProfile(wavelength_nm=632.8, min_modulation=0.15)
        pipe = SurfacePipeline(prof, baseline_zero=True)
        out = pipe.process_frame(FrameInput("step", wrapped, mod, ambient_temp_c=20.0))

        scale = 632.8 / (4.0 * math.pi)
        for idx, h in enumerate(out):
            expected = (true_phase[idx] - true_phase[0]) * scale
            self.assertAlmostEqual(h, expected, places=9, msg=f"Step smeared at pixel {idx}")

    def test_schema_v2_thermal_drift_above_and_below_ref_temp(self) -> None:
        wl = 632.8
        k_rad = 0.08  # rad / C
        prof_v2 = CalibrationProfile(
            wavelength_nm=wl,
            ref_temp_c=20.0,
            schema_version=2,
            temp_coeff_rad_per_c=k_rad,
        )
        # Above ref temp (+5 C): positive thermal drift subtracted
        expected_hot = 100.0 - (wl / (4.0 * math.pi)) * k_rad * 5.0
        self.assertAlmostEqual(compensate_thermal_drift(100.0, 25.0, prof_v2), expected_hot, places=9)

        # Below ref temp (-4 C): negative delta_t -> drift has opposite sign
        expected_cold = 100.0 - (wl / (4.0 * math.pi)) * k_rad * (-4.0)
        self.assertAlmostEqual(compensate_thermal_drift(100.0, 16.0, prof_v2), expected_cold, places=9)

        # NaN propagation
        self.assertTrue(math.isnan(compensate_thermal_drift(math.nan, 25.0, prof_v2)))

    def test_cross_channel_batch_isolation_and_all_masked_frame(self) -> None:
        prof = CalibrationProfile(
            wavelength_nm=532.0,
            ref_temp_c=20.0,
            schema_version=2,
            temp_coeff_rad_per_c=0.05,
            min_modulation=0.20,
        )
        pipe = SurfacePipeline(prof, baseline_zero=True)

        # Channel A has non-zero initial phase 1.8 rad at 24 C
        ch_a = FrameInput("ch_a", [_wrap(1.8 + 0.5 * i) for i in range(6)], [0.9] * 6, 24.0)
        # Channel B has all pixels masked (dark frame)
        ch_b = FrameInput("ch_b", [0.1, -2.0, 1.5], [0.02, 0.05, 0.01], 24.0)
        # Channel C starts with 1 masked pixel, then valid phase starting at -1.1 rad at 18 C
        ch_c = FrameInput(
            "ch_c",
            [2.9, _wrap(-1.1), _wrap(-0.4), _wrap(0.3)],
            [0.05, 0.88, 0.91, 0.93],
            18.0,
        )

        batch = pipe.process_batch([ch_a, ch_b, ch_c])
        self.assertAlmostEqual(batch["ch_a"][0], 0.0, places=9)
        self.assertTrue(all(math.isnan(v) for v in batch["ch_b"]))
        self.assertTrue(math.isnan(batch["ch_c"][0]))
        # First valid pixel of ch_c MUST be zeroed independently to 0.0 nm
        self.assertAlmostEqual(batch["ch_c"][1], 0.0, places=9)
        scale = 532.0 / (4.0 * math.pi)
        self.assertAlmostEqual(batch["ch_c"][2], 0.7 * scale, places=9)
        self.assertAlmostEqual(batch["ch_c"][3], 1.4 * scale, places=9)

    def test_randomized_seeded_profiles_defeat_hardcoding(self) -> None:
        rng = random.Random(20261121)
        for trial in range(25):
            wl = rng.uniform(405.0, 1550.0)
            k_rad = rng.uniform(0.01, 0.25)
            temp = rng.uniform(10.0, 35.0)
            prof = CalibrationProfile(
                wavelength_nm=wl,
                ref_temp_c=20.0,
                schema_version=2,
                temp_coeff_rad_per_c=k_rad,
                min_modulation=0.18,
            )
            pipe = SurfacePipeline(prof, baseline_zero=True)

            cur = rng.uniform(-2.5, 2.5)
            true_p: list[float] = []
            mod: list[float] = []
            wrapped: list[float] = []
            idx = 0
            while idx < 30:
                if rng.random() < 0.2 and idx not in (2, 29):
                    true_p.append(math.nan)
                    mod.append(rng.uniform(0.0, 0.12))
                    wrapped.append(rng.uniform(-math.pi, math.pi))
                else:
                    cur += rng.uniform(-2.2, 2.2)  # < pi jump between adjacent valid samples
                    true_p.append(cur)
                    mod.append(rng.uniform(0.25, 1.0))
                    wrapped.append(_wrap(cur))
                idx += 1

            out = pipe.process_frame(FrameInput(f"t{trial}", wrapped, mod, temp))
            valid_indices = [i for i, m in enumerate(mod) if m >= 0.18]
            first_i = valid_indices[0]
            scale = wl / (4.0 * math.pi)
            for i in range(30):
                if mod[i] < 0.18:
                    self.assertTrue(math.isnan(out[i]))
                else:
                    # Thermal drift is uniform across a single-temp frame, so baseline_zero cancels constant offset
                    expected = (true_p[i] - true_p[first_i]) * scale
                    self.assertAlmostEqual(out[i], expected, places=7)


if __name__ == "__main__":
    unittest.main()
