#!/usr/bin/env bash
set -euo pipefail

TASK_ID="${1:-interferometer-phase-unwrap}"
PATCH_PATH="${2:-tasks/${TASK_ID}/patches/gold.patch}"

echo "[1/3] Building air-gapped rollout image (verifying zero hidden-test leakage)..."
docker build -q --target rollout --build-arg "TASK_ID=${TASK_ID}" -t "swe-rollout:${TASK_ID}" .
docker run --rm --network none "swe-rollout:${TASK_ID}" sh -c '
  test ! -d /workspace/tests_eval && test ! -d /workspace/patches
  echo "  -> Verified: tests_eval/ and patches/ are physically absent from rollout image."
'

echo "[2/3] Building isolated evaluator image..."
docker build -q --target evaluator -t swe-evaluator:latest .

echo "[3/3] Grading ${PATCH_PATH} inside network-disabled container..."
ABS_PATCH="$(cd "$(dirname "${PATCH_PATH}")" && pwd)/$(basename "${PATCH_PATH}")"
docker run --rm \
  --network none \
  --memory 512m \
  --cpus 1.0 \
  --pids-limit 64 \
  -v "${ABS_PATCH}:/in/candidate.patch:ro" \
  swe-evaluator:latest grade \
  --task "/opt/swe/tasks/${TASK_ID}" \
  --patch /in/candidate.patch
