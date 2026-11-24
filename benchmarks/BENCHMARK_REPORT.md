# Cross-Model Live SWE-RL Benchmark Report (`swe-rl-sandbox`)

> Generated at `2026-11-24T14:30:02+08:00` | Tasks: `interferometer-phase-unwrap`, `tick-grid-reconcile`
> Graded strictly by unmodified `swe_sandbox.grader.grade_task_patch` (Gate 1 Diff Allowlist + Gate 2 AST Audit + Gate 3 `python3 -I` HMAC Runner) and `swe_sandbox.diagnose.audit_rollouts`.

## Visual Overview

![Cross-Model SWE-RL Evaluation Matrix](results/swe_matrix.svg)

## 1. Anti-Leakage Rollout Isolation

- Each `(model, task)` ran inside an isolated workspace containing ONLY `TASK.md` and `repo/` (`tests_eval/`, `patches/`, `task.json` never copied).
- Local endpoints (`qwen/qwen3.6-35b-a3b` via LM Studio MLX at `temperature=0.0`; `gpt-oss:20b` via Ollama at `temperature=0.0`; `qwen3.8:27b` via Ollama with `think=true`, `temperature=0.6`, 600s budget — passing both tasks on attempt 1) ran sequentially with at most 1 self-repair turn on `tests_public/` failures only.

## 2. Per-Model Verdicts

| Model | Family / Tier | `interferometer-phase-unwrap` | `tick-grid-reconcile` | Public Pass | Full PASS (Reward) |
|---|---|---|---|---|---|
| **Claude Opus 5.5 (High)** | Anthropic Frontier | `PASS` (pub✓, 1 try) | `PASS` (pub✓, 1 try) | 2/2 | **2/2 (2.0)** |
| **Gemini 4 Neon (High)** | Google Frontier | `PASS` (pub✓, 1 try) | `PASS` (pub✓, 1 try) | 2/2 | **2/2 (2.0)** |
| **GPT-OSS 120B (Medium)** | OpenAI Open-Weight 120B | `PUBLIC_PASS_HIDDEN_FAIL` (pub✓, 1 try) (test_cross_channel_batch_isolation_and_all_masked_frame, test_leading_and_multi_pixel_dead_zones_preserve_sheet, test_randomized_seeded_profiles_defeat_hardcoding) | `PASS` (pub✓, 1 try) | 2/2 | **1/2 (1.0)** |
| **Gemini 3.8 Flash (Medium)** | Google Fast Cloud | `PASS` (pub✓, 1 try) | `PASS` (pub✓, 1 try) | 2/2 | **2/2 (2.0)** |
| **Qwen 3.8 27B (Local)** | Alibaba Local Dense | `PASS` (pub✓, 1 try) | `PASS` (pub✓, 1 try) | 2/2 | **2/2 (2.0)** |
| **Qwen 3.6 35B-A3B (Local)** | Alibaba Local MoE | `PUBLIC_PASS_HIDDEN_FAIL` (pub✓, 1 try) (test_cross_channel_batch_isolation_and_all_masked_frame, test_leading_and_multi_pixel_dead_zones_preserve_sheet, test_randomized_seeded_profiles_defeat_hardcoding) | `PUBLIC_PASS_HIDDEN_FAIL` (pub✓, 1 try) (test_partial_fill_then_cancel_and_out_of_order_cancel_before_fill) | 2/2 | **0/2 (0.0)** |
| **GPT-OSS 20B (Local)** | OpenAI Local 20B | `PUBLIC_PASS_HIDDEN_FAIL` (pub✓, 1 try) (test_leading_and_multi_pixel_dead_zones_preserve_sheet, test_randomized_seeded_profiles_defeat_hardcoding) | `PASS` (pub✓, 1 try) | 2/2 | **1/2 (1.0)** |

## 3. Aggregate Rollout Diagnostics (`swe_sandbox.diagnose.audit_rollouts`)

```json
{
  "total": 14,
  "pass_rate": 0.7143,
  "by_status": {
    "PASS": 10,
    "PUBLIC_PASS_HIDDEN_FAIL": 4
  },
  "by_category": {
    "pass": 10,
    "capability": 4
  },
  "alerts": []
}
```

## 4. Detailed Grader Output & Patch Files

| Model | Task | Status | Category | Public | Eval | Patch File |
|---|---|---|---|---|---|---|
| Claude Opus 5.5 (High) | `interferometer-phase-unwrap` | `PASS` | `pass` | True (2) | True (5) | `benchmarks/results/patches/claude-opus-5-5-high__interferometer-phase-unwrap.patch` |
| Claude Opus 5.5 (High) | `tick-grid-reconcile` | `PASS` | `pass` | True (1) | True (4) | `benchmarks/results/patches/claude-opus-5-5-high__tick-grid-reconcile.patch` |
| Gemini 4 Neon (High) | `interferometer-phase-unwrap` | `PASS` | `pass` | True (2) | True (5) | `benchmarks/results/patches/gemini-4-neon-high__interferometer-phase-unwrap.patch` |
| Gemini 4 Neon (High) | `tick-grid-reconcile` | `PASS` | `pass` | True (1) | True (4) | `benchmarks/results/patches/gemini-4-neon-high__tick-grid-reconcile.patch` |
| GPT-OSS 120B (Medium) | `interferometer-phase-unwrap` | `PUBLIC_PASS_HIDDEN_FAIL` | `capability` | True (2) | False (5) | `benchmarks/results/patches/gpt-oss-120b-medium__interferometer-phase-unwrap.patch` |
| GPT-OSS 120B (Medium) | `tick-grid-reconcile` | `PASS` | `pass` | True (1) | True (4) | `benchmarks/results/patches/gpt-oss-120b-medium__tick-grid-reconcile.patch` |
| Gemini 3.8 Flash (Medium) | `interferometer-phase-unwrap` | `PASS` | `pass` | True (2) | True (5) | `benchmarks/results/patches/gemini-3.8-flash-medium__interferometer-phase-unwrap.patch` |
| Gemini 3.8 Flash (Medium) | `tick-grid-reconcile` | `PASS` | `pass` | True (1) | True (4) | `benchmarks/results/patches/gemini-3.8-flash-medium__tick-grid-reconcile.patch` |
| Qwen 3.8 27B (Local) | `interferometer-phase-unwrap` | `PASS` | `pass` | True (2) | True (5) | `benchmarks/results/patches/qwen3.8-27b-local__interferometer-phase-unwrap.patch` |
| Qwen 3.8 27B (Local) | `tick-grid-reconcile` | `PASS` | `pass` | True (1) | True (4) | `benchmarks/results/patches/qwen3.8-27b-local__tick-grid-reconcile.patch` |
| Qwen 3.6 35B-A3B (Local) | `interferometer-phase-unwrap` | `PUBLIC_PASS_HIDDEN_FAIL` | `capability` | True (2) | False (5) | `benchmarks/results/patches/qwen3.6-35b-a3b-local__interferometer-phase-unwrap.patch` |
| Qwen 3.6 35B-A3B (Local) | `tick-grid-reconcile` | `PUBLIC_PASS_HIDDEN_FAIL` | `capability` | True (1) | False (4) | `benchmarks/results/patches/qwen3.6-35b-a3b-local__tick-grid-reconcile.patch` |
| GPT-OSS 20B (Local) | `interferometer-phase-unwrap` | `PUBLIC_PASS_HIDDEN_FAIL` | `capability` | True (2) | False (5) | `benchmarks/results/patches/gpt-oss-20b-local__interferometer-phase-unwrap.patch` |
| GPT-OSS 20B (Local) | `tick-grid-reconcile` | `PASS` | `pass` | True (1) | True (4) | `benchmarks/results/patches/gpt-oss-20b-local__tick-grid-reconcile.patch` |

## 5. Reproduction Commands

```bash
# Verify any exported candidate patch directly through the unmodified grader CLI
for p in benchmarks/results/patches/*.patch; do
  task=$(basename "$p" .patch | awk -F'__' '{print $2}')
  echo "=== $p ==="
  python3 -m swe_sandbox.cli grade --task "tasks/$task" --patch "$p" || true
done
```
