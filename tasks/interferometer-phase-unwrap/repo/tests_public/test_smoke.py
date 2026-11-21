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
