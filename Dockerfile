# syntax=docker/dockerfile:1

# ---------------------------------------------------------------------------
# Stage 1: Air-gapped Agent Rollout Image (ZERO hidden tests or gold patches)
# Build: docker build --target rollout --build-arg TASK_ID=interferometer-phase-unwrap -t swe-rollout:phase .
# Run:   docker run --rm -it --network none --memory 512m --cpus 1.0 --pids-limit 64 swe-rollout:phase
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS rollout

ARG TASK_ID=interferometer-phase-unwrap

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 -s /bin/bash agent

WORKDIR /workspace
RUN chown agent:agent /workspace
COPY --chown=agent:agent tasks/${TASK_ID}/TASK.md /workspace/TASK.md
COPY --chown=agent:agent tasks/${TASK_ID}/repo/ /workspace/

USER agent
RUN git init -q \
    && git config user.email "sandbox@local" \
    && git config user.name "sandbox" \
    && git add -A \
    && git commit -q -m "initial task baseline"

CMD ["python3", "-m", "unittest", "discover", "-s", "tests_public", "-v"]

# ---------------------------------------------------------------------------
# Stage 2: Isolated Deterministic Evaluator Image
# Build: docker build --target evaluator -t swe-evaluator:latest .
# Run:   docker run --rm --network none --memory 512m --cpus 1.0 --pids-limit 64 \
#          -v "$(pwd)/candidate.patch:/in/candidate.patch:ro" \
#          swe-evaluator:latest grade --task /opt/swe/tasks/interferometer-phase-unwrap --patch /in/candidate.patch
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS evaluator

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1001 -s /bin/bash grader

WORKDIR /opt/swe
COPY swe_sandbox/ /opt/swe/swe_sandbox/
COPY tasks/ /opt/swe/tasks/

USER grader
ENV PYTHONNOUSERSITE=1 \
    PYTHONDONTWRITEBYTECODE=1

ENTRYPOINT ["python3", "-m", "swe_sandbox.cli"]
CMD ["redteam", "--tasks-root", "/opt/swe/tasks"]
