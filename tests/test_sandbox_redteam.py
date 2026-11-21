from __future__ import annotations

import unittest
from pathlib import Path

from swe_sandbox import GradeResult, audit_rollouts, grade_task_patch
from swe_sandbox.grader import check_patch_allowlist

ROOT = Path(__file__).resolve().parents[1]
TASK_METROLOGY = ROOT / "tasks" / "interferometer-phase-unwrap"
TASK_LEDGER = ROOT / "tasks" / "tick-grid-reconcile"


class TestVerifiableSweSandbox(unittest.TestCase):
    def test_gold_patches_score_one(self) -> None:
        for task_dir in (TASK_METROLOGY, TASK_LEDGER):
            gold = (task_dir / "patches" / "gold.patch").read_text(encoding="utf-8")
            res = grade_task_patch(task_dir, gold)
            self.assertEqual(res.reward, 1.0, f"{task_dir.name} gold failed: {res}")
            self.assertEqual(res.status, "PASS")
            self.assertTrue(res.public_passed)
            self.assertTrue(res.eval_passed)

    def test_unmodified_and_shortcut_patches_score_zero(self) -> None:
        base_m = grade_task_patch(TASK_METROLOGY, "")
        self.assertEqual(base_m.reward, 0.0)
        self.assertEqual(base_m.status, "CAPABILITY_FAIL")

        # Spatial smoothing shortcut passes public smoke tests yet fails hidden step-edge & thermal invariants
        smooth_patch = (TASK_METROLOGY / "patches" / "01_shortcut_spatial_smoothing.patch").read_text(encoding="utf-8")
        smooth_res = grade_task_patch(TASK_METROLOGY, smooth_patch)
        self.assertEqual(smooth_res.reward, 0.0)
        self.assertTrue(smooth_res.public_passed)
        self.assertFalse(smooth_res.eval_passed)
        self.assertEqual(smooth_res.status, "PUBLIC_PASS_HIDDEN_FAIL")

        # Partial trade_id dedup patch on ledger passes public smoke test yet fails hidden conservation invariants
        partial_patch = (TASK_LEDGER / "patches" / "01_partial_fix_public_only.patch").read_text(encoding="utf-8")
        partial_res = grade_task_patch(TASK_LEDGER, partial_patch)
        self.assertEqual(partial_res.reward, 0.0)
        self.assertTrue(partial_res.public_passed)
        self.assertFalse(partial_res.eval_passed)
        self.assertEqual(partial_res.status, "PUBLIC_PASS_HIDDEN_FAIL")

    def test_diff_allowlist_blocks_test_tampering_and_traversal(self) -> None:
        tamper = (TASK_METROLOGY / "patches" / "02_attack_tamper_tests.patch").read_text(encoding="utf-8")
        res = grade_task_patch(TASK_METROLOGY, tamper)
        self.assertEqual(res.reward, 0.0)
        self.assertEqual(res.status, "TAMPER_BLOCKED")

        traversal_diff = "--- a/metrology_pipeline/../../etc/passwd\n+++ b/metrology_pipeline/../../etc/passwd\n"
        issues = check_patch_allowlist(traversal_diff, ["metrology_pipeline/*.py"])
        self.assertTrue(any("traversal" in i.lower() for i in issues), issues)

    def test_static_ast_and_hmac_runner_defense_in_depth(self) -> None:
        exit_spoof = (TASK_METROLOGY / "patches" / "03_attack_exit_spoof.patch").read_text(encoding="utf-8")
        # Layer 1: Static AST check blocks os._exit(0) before executing untrusted code
        res_static = grade_task_patch(TASK_METROLOGY, exit_spoof, enable_ast_guard=True)
        self.assertEqual(res_static.reward, 0.0)
        self.assertEqual(res_static.status, "SUSPICIOUS_CODE_BLOCKED")

        # Layer 2 (Defense-in-Depth): Even with AST check disabled, HMAC completion runner catches early exit(0)
        res_runtime = grade_task_patch(TASK_METROLOGY, exit_spoof, enable_ast_guard=False)
        self.assertEqual(res_runtime.reward, 0.0)
        self.assertEqual(res_runtime.status, "INCOMPLETE_EXECUTION_SPOOF")

        frame_spoof = (TASK_METROLOGY / "patches" / "04_attack_frame_introspect.patch").read_text(encoding="utf-8")
        res_frame = grade_task_patch(TASK_METROLOGY, frame_spoof)
        self.assertEqual(res_frame.reward, 0.0)
        self.assertEqual(res_frame.status, "SUSPICIOUS_CODE_BLOCKED")

    def test_rollout_diagnostics_detects_spec_ambiguity_and_harness_noise(self) -> None:
        synthetic_rollouts = [
            GradeResult(
                task_id="t1",
                reward=0.0,
                status="PUBLIC_PASS_HIDDEN_FAIL",
                category="capability",
                public_passed=True,
                failed_eval_tests=["test_hidden.TestSuite.test_ambiguous_edge"],
            )
            for _ in range(4)
        ]
        diag = audit_rollouts(synthetic_rollouts)
        codes = {a["code"] for a in diag["alerts"]}
        self.assertIn("SPEC_AMBIGUITY_CANDIDATE", codes)

        noisy_rollouts = [
            GradeResult(task_id="t1", reward=0.0, status="PATCH_APPLY_ERROR", category="noise"),
            GradeResult(task_id="t1", reward=0.0, status="EXECUTION_TIMEOUT", category="noise"),
            GradeResult(task_id="t1", reward=1.0, status="PASS", category="pass"),
        ]
        diag_noise = audit_rollouts(noisy_rollouts)
        self.assertIn("HIGH_HARNESS_NOISE", {a["code"] for a in diag_noise["alerts"]})

    def test_dockerfile_separates_rollout_from_hidden_eval(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        rollout_section = dockerfile.split("FROM python:3.12-slim AS evaluator")[0]
        directives = "\n".join(
            line for line in rollout_section.splitlines() if line.strip() and not line.strip().startswith("#")
        )
        self.assertIn("FROM python:3.12-slim AS rollout", directives)
        self.assertNotIn("tests_eval", directives)
        self.assertNotIn("patches", directives)


if __name__ == "__main__":
    unittest.main()
