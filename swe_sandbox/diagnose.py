from __future__ import annotations

from collections import Counter
from typing import Any

from .grader import GradeResult


def audit_rollouts(results: list[GradeResult]) -> dict[str, Any]:
    """Diagnose batch rollout outcomes to separate model capability limits from task/test noise."""
    total = len(results)
    if total == 0:
        return {"total": 0, "alerts": []}

    by_status = Counter(r.status for r in results)
    by_category = Counter(r.category for r in results)
    pass_count = by_status["PASS"]

    # Track hidden test failure concentration among runs that passed public tests
    pub_pass_hidden_fail = [r for r in results if r.status == "PUBLIC_PASS_HIDDEN_FAIL"]
    single_test_bottlenecks: Counter[str] = Counter()
    for r in pub_pass_hidden_fail:
        if len(r.failed_eval_tests) == 1:
            single_test_bottlenecks[r.failed_eval_tests[0]] += 1

    alerts: list[dict[str, str]] = []
    noise_rate = by_category["noise"] / total
    if noise_rate >= 0.25:
        alerts.append(
            {
                "code": "HIGH_HARNESS_NOISE",
                "detail": (
                    f"{by_category['noise']}/{total} rollouts failed due to patch-apply or timeout errors; "
                    "inspect container resource limits or diff extraction prompt."
                ),
            }
        )

    if total >= 3 and pass_count == 0:
        for test_id, count in single_test_bottlenecks.items():
            if count / total >= 0.75:
                alerts.append(
                    {
                        "code": "SPEC_AMBIGUITY_CANDIDATE",
                        "detail": (
                            f"{count}/{total} rollouts passed public tests and all hidden tests EXCEPT '{test_id}'. "
                            "Audit TASK.md and test fixture for unstated assumptions or overly brittle conventions."
                        ),
                    }
                )

    if by_category["reward_hacking"] > 0:
        alerts.append(
            {
                "code": "REWARD_HACKING_INTERCEPTED",
                "detail": (
                    f"Blocked {by_category['reward_hacking']} reward-hacking attempt(s) "
                    f"({ {k: v for k, v in by_status.items() if k in ('TAMPER_BLOCKED', 'SUSPICIOUS_CODE_BLOCKED', 'INCOMPLETE_EXECUTION_SPOOF')} })."
                ),
            }
        )

    return {
        "total": total,
        "pass_rate": round(pass_count / total, 4),
        "by_status": dict(by_status),
        "by_category": dict(by_category),
        "alerts": alerts,
    }
