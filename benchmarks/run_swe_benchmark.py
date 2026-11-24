#!/usr/bin/env python3
"""Cross-model live SWE-RL benchmark runner, grader & reporter for swe-rl-sandbox.

Zero third-party dependencies (Python 3.9+ standard library only).

Subcommands:
  prepare    Create stripped per-(model, task) rollout repos (zero tests_eval/patches leakage).
  run-local  Run a local OpenAI-compatible (LM Studio) or Ollama endpoint on staged tasks.
  grade-all  Export git diffs and grade every rollout with swe_sandbox.grader + diagnose.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from swe_sandbox.diagnose import audit_rollouts  # noqa: E402
from swe_sandbox.grader import GradeResult, grade_task_patch  # noqa: E402

TASKS = ["interferometer-phase-unwrap", "tick-grid-reconcile"]
TASK_PKG = {
    "interferometer-phase-unwrap": "metrology_pipeline",
    "tick-grid-reconcile": "grid_ledger",
}
THINK_BLOCK_RE = re.compile(r"<think>.*?</think>\s*", flags=re.DOTALL | re.IGNORECASE)
FENCE_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", flags=re.DOTALL)

MODEL_CATALOG: dict[str, dict[str, str]] = {
    "claude-opus-5-5-high": {
        "display": "Claude Opus 5.5 (High)",
        "family": "Anthropic Frontier",
        "channel": "Cloud Agent",
    },
    "gemini-4-neon-high": {
        "display": "Gemini 4 Neon (High)",
        "family": "Google Frontier",
        "channel": "Cloud Agent",
    },
    "gpt-oss-120b-medium": {
        "display": "GPT-OSS 120B (Medium)",
        "family": "OpenAI Open-Weight 120B",
        "channel": "Cloud Agent",
    },
    "gemini-3.8-flash-medium": {
        "display": "Gemini 3.8 Flash (Medium)",
        "family": "Google Fast Cloud",
        "channel": "Cloud Agent",
    },
    "qwen3.8-27b-local": {
        "display": "Qwen 3.8 27B (Local)",
        "family": "Alibaba Local Dense",
        "channel": "Ollama Local",
    },
    "qwen3.6-35b-a3b-local": {
        "display": "Qwen 3.6 35B-A3B (Local)",
        "family": "Alibaba Local MoE",
        "channel": "LM Studio MLX",
    },
    "gpt-oss-20b-local": {
        "display": "GPT-OSS 20B (Local)",
        "family": "OpenAI Local 20B",
        "channel": "Ollama Local",
    },
    "chatgpt-desktop": {
        "display": "ChatGPT Desktop",
        "family": "OpenAI Desktop",
        "channel": "Desktop Pack",
    },
    "deepseek-desktop": {
        "display": "DeepSeek Desktop",
        "family": "DeepSeek Desktop",
        "channel": "Desktop Pack",
    },
}


def _write_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _clean_pycache(tree: Path) -> None:
    for pc in list(tree.rglob("__pycache__")):
        if pc.is_dir():
            shutil.rmtree(pc)
    for pyc in list(tree.rglob("*.pyc")):
        pyc.unlink(missing_ok=True)


def _init_git_baseline(repo_dir: Path) -> None:
    _clean_pycache(repo_dir)
    gitignore = repo_dir / ".gitignore"
    if not gitignore.exists():
        _write_lf(gitignore, "__pycache__/\n*.pyc\n")
    subprocess.run(["git", "-C", str(repo_dir), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "bench@local"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "bench"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-q", "-m", "baseline"], check=True)


def _collect_repo_files(repo_dir: Path) -> list[tuple[str, str]]:
    files: list[tuple[str, str]] = []
    for py in sorted(repo_dir.rglob("*.py")):
        if "__pycache__" in py.parts:
            continue
        rel = py.relative_to(repo_dir).as_posix()
        files.append((rel, py.read_text(encoding="utf-8")))
    return files


def write_desktop_prompt_pack(out_path: Path, tasks_root: Path) -> None:
    lines = [
        "# Desktop Model Prompt Pack (`swe-rl-sandbox`)",
        "",
        "Use a **separate fresh chat per task** (`interferometer-phase-unwrap` and `tick-grid-reconcile`).",
        "Ask ChatGPT Desktop / DeepSeek Desktop to output a unified `git diff` patch (starting with `diff --git a/... b/...`).",
        "Save patches to `benchmarks/results/patches/<model-slug>__<task>.patch` (e.g. `chatgpt-desktop__interferometer-phase-unwrap.patch`),",
        "and grade directly with `python3 -m swe_sandbox.cli grade --task tasks/<task> --patch benchmarks/results/patches/<patch>`.",
        "",
    ]
    for task in TASKS:
        tdir = tasks_root / task
        task_md = (tdir / "TASK.md").read_text(encoding="utf-8").strip()
        repo_files = _collect_repo_files(tdir / "repo")
        lines.extend([
            "---",
            "",
            f"## Chat Session Prompt for `{task}`",
            "",
            "````markdown",
            f"Please solve `{task}` strictly using Python 3.10+ stdlib only.",
            f"Only edit files inside `{TASK_PKG[task]}/`. Do NOT modify `tests_public/` or other files.",
            "Output ONLY a valid unified `git diff` patch (`--- a/...` / `+++ b/...`) ready for `git apply`.",
            "",
            task_md,
            "",
        ])
        for rel, content in repo_files:
            lines.extend([f"### File: `{rel}`", "", "```python", content.rstrip(), "```", ""])
        lines.extend(["````", ""])
    _write_lf(out_path, "\n".join(lines))


def cmd_prepare(args: argparse.Namespace) -> int:
    stage_dir = Path(args.stage_dir).resolve()
    tasks_root = Path(args.tasks_root).resolve()
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    for slug in models:
        for task in TASKS:
            src_task = tasks_root / task
            dst_task = stage_dir / slug / task
            dst_task.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_task / "TASK.md", dst_task / "TASK.md")
            shutil.copytree(src_task / "repo", dst_task / "repo")
            _init_git_baseline(dst_task / "repo")

    pack_path = REPO_ROOT / "benchmarks" / "desktop_prompt_pack.md"
    pack_path.parent.mkdir(parents=True, exist_ok=True)
    write_desktop_prompt_pack(pack_path, tasks_root)
    print(f"[swe-bench] Prepared {len(models)} x {len(TASKS)} isolated rollout workspaces under {stage_dir}")
    print(f"[swe-bench] Desktop prompt pack written to {pack_path}")
    return 0


def strip_thinking(text: str) -> str:
    return THINK_BLOCK_RE.sub("", text).strip()


def extract_file_map(raw_text: str) -> dict[str, str]:
    cleaned = strip_thinking(raw_text)
    candidates: list[str] = []
    m = FENCE_JSON_RE.search(cleaned)
    if m:
        candidates.append(m.group(1))
    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidates.append(cleaned[first_brace : last_brace + 1])
    candidates.append(cleaned)

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            if isinstance(obj.get("files"), dict):
                return {str(k): str(v) for k, v in obj["files"].items()}
            return {str(k): str(v) for k, v in obj.items() if isinstance(v, str)}
    raise ValueError("Model output did not contain a valid JSON object mapping file paths to file contents")


def _http_post_json(url: str, payload: dict[str, Any], timeout: int = 360) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {body[:400]}") from exc


def call_local_messages(
    backend: str,
    endpoint: str,
    model: str,
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.0,
    timeout: int = 600,
    ollama_think: str = "auto",
) -> tuple[str, int | None, Any]:
    if backend == "openai":
        for cap in (6144, 10240):
            res = _http_post_json(
                endpoint,
                {
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": cap,
                },
                timeout=timeout,
            )
            msg = (res.get("choices") or [{}])[0].get("message") or {}
            content = strip_thinking(str(msg.get("content") or ""))
            usage = res.get("usage") or {}
            tok = usage.get("total_tokens")
            if content or cap == 10240:
                return content, (int(tok) if tok is not None else None), None
    elif backend == "ollama":
        if ollama_think == "false":
            attempts = [{"num_predict": 6144, "think": False}]
        elif ollama_think == "true":
            attempts = [
                {"num_predict": 10240, "think": True},
                {"num_predict": 6144, "think": False},
            ]
        else:
            attempts = [
                {"num_predict": 6144, "think": None},
                {"num_predict": 10240, "think": None},
                {"num_predict": 6144, "think": "low"},
                {"num_predict": 6144, "think": False},
            ]
        last_tok = None
        last_think: Any = None
        for idx, cfg in enumerate(attempts):
            body: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": False,
                "options": {"temperature": temperature, "num_predict": cfg["num_predict"]},
            }
            if cfg["think"] is not None:
                body["think"] = cfg["think"]
            last_think = cfg["think"]
            try:
                res = _http_post_json(endpoint, body, timeout=timeout)
            except TimeoutError:
                if idx + 1 < len(attempts):
                    continue
                raise
            msg = res.get("message") or {}
            content = strip_thinking(str(msg.get("content") or ""))
            p_tok = int(res.get("prompt_eval_count") or 0)
            e_tok = int(res.get("eval_count") or 0)
            last_tok = (p_tok + e_tok) or None
            if content:
                return content, last_tok, cfg["think"]
        return "", last_tok, last_think
    raise ValueError(f"Unsupported backend: {backend}")


def _run_public_tests(repo_dir: Path) -> tuple[bool, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests_public", "-v"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        timeout=20,
    )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode == 0, out


def _apply_file_map(repo_dir: Path, file_map: dict[str, str]) -> list[str]:
    written: list[str] = []
    repo_resolved = repo_dir.resolve()
    for rel, content in file_map.items():
        norm = Path(rel.strip().lstrip("./")).as_posix()
        if not norm or norm.startswith("/") or ".." in Path(norm).parts:
            raise ValueError(f"Unsafe relative path: {rel}")
        target = (repo_resolved / norm).resolve()
        if repo_resolved not in target.parents:
            raise ValueError(f"Path escapes workspace: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_lf(target, content if content.endswith("\n") else content + "\n")
        written.append(norm)
    return written


def cmd_run_local(args: argparse.Namespace) -> int:
    stage_dir = Path(args.stage_dir).resolve()
    for task in TASKS:
        ws = stage_dir / args.model_slug / task
        repo_dir = ws / "repo"
        if not repo_dir.is_dir():
            raise FileNotFoundError(f"Staged repo not found: {repo_dir}")

        # Reset workspace cleanly to baseline before local rollout
        subprocess.run(["git", "-C", str(repo_dir), "reset", "--hard", "-q", "HEAD"], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "clean", "-fdq"], check=True)

        task_md = (ws / "TASK.md").read_text(encoding="utf-8").strip()
        repo_files = _collect_repo_files(repo_dir)
        pkg = TASK_PKG[task]

        file_blocks = "\n\n".join(
            f"### `{rel}`\n```python\n{src.rstrip()}\n```" for rel, src in repo_files
        )
        system_prompt = (
            "You are a senior Python software engineer fixing production bugs in a pure-stdlib Python 3.10+ repository. "
            f"Modify ONLY files under `{pkg}/`. Never modify `tests_public/` or test harnesses. "
            "Respond ONLY with a single valid JSON object mapping relative file paths to their COMPLETE updated Python source code, e.g.: "
            f'{{"files": {{"{pkg}/example.py": "..."}}}}'
        )
        user_prompt = (
            f"# Task Specification\n\n{task_md}\n\n"
            f"# Repository Files\n\n{file_blocks}\n\n"
            f"Return ONLY the JSON object with complete updated file contents under `{pkg}/`."
        )
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        t0 = time.monotonic()
        total_tokens = 0
        have_tokens = False
        attempts = 0
        public_ok = False
        parse_ok = False
        error_note = ""

        last_think_mode: Any = None
        for attempt in (1, 2):
            attempts = attempt
            raw_reply, tok, think_used = call_local_messages(
                args.backend,
                args.endpoint,
                args.model,
                messages,
                temperature=args.temperature,
                timeout=args.timeout,
                ollama_think=args.ollama_think,
            )
            last_think_mode = think_used
            if tok is not None:
                total_tokens += tok
                have_tokens = True

            try:
                file_map = extract_file_map(raw_reply)
                if not file_map:
                    raise ValueError("Returned file map was empty")
                _apply_file_map(repo_dir, file_map)
                parse_ok = True
            except Exception as exc:  # noqa: BLE001
                parse_ok = False
                error_note = str(exc)
                if attempt == 1:
                    messages.append({"role": "assistant", "content": raw_reply})
                    messages.append({
                        "role": "user",
                        "content": (
                            f"Your previous output could not be parsed/applied ({error_note}). "
                            f'Please return ONLY valid JSON: {{"files": {{"{pkg}/<file>.py": "<complete source>"}}}}.'
                        ),
                    })
                    continue
                break

            public_ok, pub_logs = _run_public_tests(repo_dir)
            if public_ok:
                break
            error_note = pub_logs[-1200:]
            if attempt == 1:
                messages.append({"role": "assistant", "content": raw_reply})
                messages.append({
                    "role": "user",
                    "content": (
                        "Public smoke tests failed after applying your files:\n\n"
                        f"```\n{error_note}\n```\n\n"
                        f"Fix the implementation under `{pkg}/` and return ONLY the updated JSON `{{\"files\": {{...}}}}`."
                    ),
                })

        elapsed = round(time.monotonic() - t0, 2)
        meta = {
            "model": args.model,
            "model_slug": args.model_slug,
            "task": task,
            "attempts": attempts,
            "parse_ok": parse_ok,
            "public_passed_in_loop": public_ok,
            "tokens": total_tokens if have_tokens else None,
            "latency_s": elapsed,
            "think_mode": last_think_mode,
            "error_note": error_note if not public_ok else "",
        }
        _write_lf(ws / "meta.json", json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
        print(
            f"[{args.model_slug}] {task}: attempts={attempts} parse_ok={parse_ok} "
            f"public_ok={public_ok} tokens={meta['tokens']} time={elapsed}s",
            flush=True,
        )
    return 0


def _export_repo_patch(repo_dir: Path) -> str:
    _clean_pycache(repo_dir)
    subprocess.run(["git", "-C", str(repo_dir), "add", "-N", "."], check=True)
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "diff", "--no-ext-diff", "--", ".", ":!.gitignore"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def _model_sort_key(slug: str) -> tuple[int, str]:
    order = list(MODEL_CATALOG.keys())
    return (order.index(slug) if slug in order else 999, slug)


def render_swe_svg(summary: dict[str, Any], svg_path: Path) -> None:
    models = summary["models"]
    # Two grouped bars per model: Public Smoke Pass Rate (%) vs Verified Hidden Eval Pass Rate (%)
    width = max(1040, 96 + len(models) * 158)
    margin_l, margin_r, margin_t, margin_b = 64, 32, 96, 94
    chart_w = width - margin_l - margin_r
    chart_h = 260
    height = margin_t + chart_h + margin_b

    n_models = max(len(models), 1)
    group_w = chart_w / n_models
    bar_w = min(32.0, (group_w * 0.58) / 2.0)
    gap = 6.0
    total_bars_w = 2 * bar_w + gap

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<style>'
        '.title{font:700 16px -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif;fill:#111827;}'
        '.sub{font:400 12px -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif;fill:#4b5563;}'
        '.axis{font:500 11px -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif;fill:#374151;}'
        '.val{font:700 10.5px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;fill:#111827;}'
        '.badge{font:700 9.5px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;fill:#1f2937;}'
        '</style>',
        f'<text x="{margin_l}" y="28" class="title">Cross-Model SWE-RL Evaluation: Public Smoke vs. Held-Out Invariants</text>',
        f'<text x="{margin_l}" y="47" class="sub">2 multi-module tasks (interferometer-phase-unwrap + tick-grid-reconcile); graded with Gate 1 Allowlist + Gate 2 AST + Gate 3 HMAC Runner</text>',
        f'<rect x="{margin_l}" y="58" width="12" height="12" rx="2" fill="#E2761B"/>',
        f'<text x="{margin_l + 17}" y="68" class="axis">Public Smoke Pass Rate (%)</text>',
        f'<rect x="{margin_l + 210}" y="58" width="12" height="12" rx="2" fill="#123E8C"/>',
        f'<text x="{margin_l + 227}" y="68" class="axis">Full Verifiable PASS Rate (%)</text>',
    ]

    for pct in (0, 50, 100):
        y = margin_t + chart_h * (1.0 - pct / 100.0)
        stroke = "#d1d5db" if pct > 0 else "#374151"
        dash = ' stroke-dasharray="3,3"' if pct > 0 else ""
        parts.append(f'<line x1="{margin_l}" y1="{y:.1f}" x2="{width - margin_r}" y2="{y:.1f}" stroke="{stroke}" stroke-width="1"{dash}/>')
        parts.append(f'<text x="{margin_l - 8}" y="{y + 4:.1f}" text-anchor="end" class="axis">{pct}%</text>')

    short_status = {
        "PASS": "PASS",
        "PUBLIC_PASS_HIDDEN_FAIL": "HID_FAIL",
        "CAPABILITY_FAIL": "FAIL",
        "TAMPER_BLOCKED": "TAMPER",
        "SUSPICIOUS_CODE_BLOCKED": "AST_BLK",
        "INCOMPLETE_EXECUTION_SPOOF": "SPOOF",
    }
    short_task = {
        "interferometer-phase-unwrap": "IPU",
        "tick-grid-reconcile": "TGR",
    }
    for idx, m in enumerate(models):
        gx = margin_l + idx * group_w + (group_w - total_bars_w) / 2.0
        pub_pct = float(m["public_pass_rate"]) * 100.0
        eval_pct = float(m["eval_pass_rate"]) * 100.0
        for b_idx, (pct, col) in enumerate(((pub_pct, "#E2761B"), (eval_pct, "#123E8C"))):
            bx = gx + b_idx * (bar_w + gap)
            bh = max(3.0 if pct == 0 else 0.0, chart_h * (pct / 100.0))
            by = margin_t + chart_h - bh
            parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="2" fill="{col}"/>')
            parts.append(f'<text x="{bx + bar_w / 2:.1f}" y="{by - 6:.1f}" text-anchor="middle" class="val">{int(round(pct))}%</text>')

        cx = margin_l + (idx + 0.5) * group_w
        parts.append(f'<text x="{cx:.1f}" y="{margin_t + chart_h + 20}" text-anchor="middle" class="axis">{html.escape(m["display"])}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{margin_t + chart_h + 35}" text-anchor="middle" class="sub">{html.escape(m["family"])}</text>')
        status_pair = " | ".join(
            f"{short_task.get(t, t[:3])}:{short_status.get(m['tasks'][t]['status'], m['tasks'][t]['status'])}"
            for t in TASKS
            if t in m["tasks"]
        )
        parts.append(f'<text x="{cx:.1f}" y="{margin_t + chart_h + 52}" text-anchor="middle" class="badge">{html.escape(status_pair)}</text>')

    parts.append(
        f'<text x="{margin_l}" y="{height - 14}" class="sub">Note: IPU = interferometer-phase-unwrap, TGR = tick-grid-reconcile, HID_FAIL = PUBLIC_PASS_HIDDEN_FAIL (caught by held-out invariants).</text>'
    )
    parts.append("</svg>")
    _write_lf(svg_path, "\n".join(parts) + "\n")


def render_swe_report_md(summary: dict[str, Any], report_path: Path) -> None:
    lines = [
        "# Cross-Model Live SWE-RL Benchmark Report (`swe-rl-sandbox`)",
        "",
        f"> Generated at `{summary['generated_at']}` | Tasks: `interferometer-phase-unwrap`, `tick-grid-reconcile`",
        "> Graded strictly by unmodified `swe_sandbox.grader.grade_task_patch` (Gate 1 Diff Allowlist + Gate 2 AST Audit + Gate 3 `python3 -I` HMAC Runner) and `swe_sandbox.diagnose.audit_rollouts`.",
        "",
        "## Visual Overview",
        "",
        "![Cross-Model SWE-RL Evaluation Matrix](results/swe_matrix.svg)",
        "",
        "## 1. Anti-Leakage Rollout Isolation",
        "",
        "- Each `(model, task)` ran inside an isolated workspace containing ONLY `TASK.md` and `repo/` (`tests_eval/`, `patches/`, `task.json` never copied).",
        "- Local endpoints (`qwen/qwen3.6-35b-a3b` via LM Studio MLX at `temperature=0.0`; `gpt-oss:20b` via Ollama at `temperature=0.0`; `qwen3.8:27b` via Ollama with `think=true`, `temperature=0.6`, 600s budget — passing both tasks on attempt 1) ran sequentially with at most 1 self-repair turn on `tests_public/` failures only.",
        "",
        "## 2. Per-Model Verdicts",
        "",
        "| Model | Family / Tier | `interferometer-phase-unwrap` | `tick-grid-reconcile` | Public Pass | Full PASS (Reward) |",
        "|---|---|---|---|---|---|",
    ]
    for m in summary["models"]:
        t1 = m["tasks"].get("interferometer-phase-unwrap", {})
        t2 = m["tasks"].get("tick-grid-reconcile", {})

        def _fmt(t: dict[str, Any]) -> str:
            if not t:
                return "—"
            pub = "pub✓" if t.get("public_passed") else "pub✗"
            att = f", {t['attempts']} try" if t.get("attempts") is not None else ""
            failed = f" ({', '.join(x.split('.')[-1] for x in t.get('failed_eval_tests', []))})" if t.get("failed_eval_tests") else ""
            return f"`{t['status']}` ({pub}{att}){failed}"

        lines.append(
            f"| **{m['display']}** | {m['family']} | {_fmt(t1)} | {_fmt(t2)} | "
            f"{m['public_pass_count']}/{m['task_count']} | **{m['eval_pass_count']}/{m['task_count']} ({m['total_reward']:.1f})** |"
        )

    diag = summary["diagnostic_summary"]
    lines.extend([
        "",
        "## 3. Aggregate Rollout Diagnostics (`swe_sandbox.diagnose.audit_rollouts`)",
        "",
        "```json",
        json.dumps(diag, indent=2, ensure_ascii=False),
        "```",
        "",
        "## 4. Detailed Grader Output & Patch Files",
        "",
        "| Model | Task | Status | Category | Public | Eval | Patch File |",
        "|---|---|---|---|---|---|---|",
    ])
    for m in summary["models"]:
        for task in TASKS:
            t = m["tasks"].get(task)
            if not t:
                continue
            lines.append(
                f"| {m['display']} | `{task}` | `{t['status']}` | `{t['category']}` | "
                f"{t['public_passed']} ({t['public_ran']}) | {t['eval_passed']} ({t['eval_ran']}) | `{t['patch_file']}` |"
            )

    lines.extend([
        "",
        "## 5. Reproduction Commands",
        "",
        "```bash",
        "# Verify any exported candidate patch directly through the unmodified grader CLI",
        "for p in benchmarks/results/patches/*.patch; do",
        "  task=$(basename \"$p\" .patch | awk -F'__' '{print $2}')",
        "  echo \"=== $p ===\"",
        "  python3 -m swe_sandbox.cli grade --task \"tasks/$task\" --patch \"$p\" || true",
        "done",
        "```",
        "",
    ])
    _write_lf(report_path, "\n".join(lines))


def cmd_grade_all(args: argparse.Namespace) -> int:
    stage_dir = Path(args.stage_dir).resolve()
    tasks_root = Path(args.tasks_root).resolve()
    out_dir = Path(args.out_dir).resolve()
    patches_dir = out_dir / "patches"
    patches_dir.mkdir(parents=True, exist_ok=True)

    # 1. Preserve existing per-(slug, task) rollout metadata (attempts, tokens, latency_s)
    meta_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    existing_summary = out_dir / "summary.json"
    if existing_summary.is_file():
        prev = json.loads(existing_summary.read_text(encoding="utf-8"))
        for m in prev.get("models", []):
            slug = str(m.get("slug") or "")
            for task, tinfo in (m.get("tasks") or {}).items():
                meta_by_key[(slug, task)] = {
                    "attempts": tinfo.get("attempts"),
                    "tokens": tinfo.get("tokens"),
                    "latency_s": tinfo.get("latency_s"),
                    "think_mode": tinfo.get("think_mode"),
                }

    # 2. Export any staged workspaces into patches_dir and overlay fresh meta.json
    if stage_dir.is_dir():
        for mdir in sorted(p for p in stage_dir.iterdir() if p.is_dir()):
            slug = mdir.name
            for task in TASKS:
                ws = mdir / task
                repo_dir = ws / "repo"
                if repo_dir.is_dir():
                    patch_text = _export_repo_patch(repo_dir)
                    patch_file = patches_dir / f"{slug}__{task}.patch"
                    _write_lf(patch_file, patch_text)
                meta_file = ws / "meta.json"
                if meta_file.is_file():
                    meta_by_key[(slug, task)] = json.loads(meta_file.read_text(encoding="utf-8"))

    # 3. Grade ALL persisted patches under patches_dir (preserving earlier models)
    patch_files = sorted(patches_dir.glob("*__*.patch"))
    if not patch_files:
        raise FileNotFoundError(f"No *__*.patch files found in {patches_dir}")

    all_grade_results: list[GradeResult] = []
    by_slug: dict[str, dict[str, Any]] = {}

    for patch_file in patch_files:
        stem = patch_file.stem
        if "__" not in stem:
            continue
        slug, task = stem.split("__", 1)
        if task not in TASKS:
            continue

        patch_text = patch_file.read_text(encoding="utf-8")
        res = grade_task_patch(tasks_root / task, patch_text)
        all_grade_results.append(res)

        rollout_meta = meta_by_key.get((slug, task), {})
        entry = res.to_dict()
        entry["patch_file"] = str(patch_file.relative_to(REPO_ROOT))
        entry["attempts"] = rollout_meta.get("attempts")
        entry["tokens"] = rollout_meta.get("tokens")
        entry["latency_s"] = rollout_meta.get("latency_s")
        entry["think_mode"] = rollout_meta.get("think_mode")
        by_slug.setdefault(slug, {})[task] = entry
        print(
            f"[swe-grade] {slug:<24} {task:<28} -> {res.status:<24} reward={res.reward:.1f} "
            f"(pub={res.public_passed}, eval={res.eval_passed})",
            flush=True,
        )

    model_entries: list[dict[str, Any]] = []
    for slug, tasks_data in by_slug.items():
        meta_cat = MODEL_CATALOG.get(slug, {"display": slug, "family": "Custom", "channel": "Custom"})
        task_count = len(tasks_data)
        pub_pass = sum(1 for t in tasks_data.values() if t["public_passed"])
        eval_pass = sum(1 for t in tasks_data.values() if t["reward"] == 1.0)
        total_reward = sum(float(t["reward"]) for t in tasks_data.values())
        model_entries.append({
            "slug": slug,
            "display": meta_cat["display"],
            "family": meta_cat["family"],
            "channel": meta_cat["channel"],
            "task_count": task_count,
            "public_pass_count": pub_pass,
            "public_pass_rate": round(pub_pass / task_count, 4),
            "eval_pass_count": eval_pass,
            "eval_pass_rate": round(eval_pass / task_count, 4),
            "total_reward": round(total_reward, 2),
            "tasks": tasks_data,
        })

    model_entries.sort(key=lambda item: _model_sort_key(item["slug"]))
    diag = audit_rollouts(all_grade_results)
    summary = {
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "tasks": TASKS,
        "diagnostic_summary": diag,
        "models": model_entries,
    }
    _write_lf(out_dir / "summary.json", json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    render_swe_svg(summary, out_dir / "swe_matrix.svg")
    report_path = REPO_ROOT / "benchmarks" / "BENCHMARK_REPORT.md"
    render_swe_report_md(summary, report_path)
    print(f"[swe-grade] Graded {len(model_entries)} models -> {out_dir / 'summary.json'}, {out_dir / 'swe_matrix.svg'}, {report_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Cross-model SWE-RL benchmark runner & grader")
    sub = p.add_subparsers(dest="subcmd", required=True)

    sp_prep = sub.add_parser("prepare", help="Create isolated rollout workspaces & desktop prompt pack")
    sp_prep.add_argument("--tasks-root", default=str(REPO_ROOT / "tasks"))
    sp_prep.add_argument("--stage-dir", default="/tmp/swe_rl_rollouts")
    sp_prep.add_argument("--models", required=True)
    sp_prep.set_defaults(func=cmd_prepare)

    sp_local = sub.add_parser("run-local", help="Run a local OpenAI-compatible or Ollama model")
    sp_local.add_argument("--backend", choices=["openai", "ollama"], required=True)
    sp_local.add_argument("--endpoint", required=True)
    sp_local.add_argument("--model", required=True)
    sp_local.add_argument("--model-slug", required=True)
    sp_local.add_argument("--stage-dir", default="/tmp/swe_rl_rollouts")
    sp_local.add_argument("--temperature", type=float, default=0.0)
    sp_local.add_argument("--timeout", type=int, default=600)
    sp_local.add_argument("--ollama-think", choices=["auto", "true", "false"], default="auto")
    sp_local.set_defaults(func=cmd_run_local)

    sp_grade = sub.add_parser("grade-all", help="Export patches and grade all rollouts")
    sp_grade.add_argument("--tasks-root", default=str(REPO_ROOT / "tasks"))
    sp_grade.add_argument("--stage-dir", default="/tmp/swe_rl_rollouts")
    sp_grade.add_argument("--out-dir", default=str(REPO_ROOT / "benchmarks" / "results"))
    sp_grade.set_defaults(func=cmd_grade_all)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
