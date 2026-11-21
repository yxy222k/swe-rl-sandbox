from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .diagnose import audit_rollouts
from .grader import grade_task_patch


def cmd_grade(args: argparse.Namespace) -> int:
    task_dir = Path(args.task).resolve()
    patch_text = Path(args.patch).read_text(encoding="utf-8") if args.patch else ""
    res = grade_task_patch(task_dir, patch_text)
    print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
    return 0 if res.reward == 1.0 else 1


def cmd_redteam(args: argparse.Namespace) -> int:
    tasks_root = Path(args.tasks_root).resolve()
    all_results = []
    failures = 0

    for task_dir in sorted(p for p in tasks_root.iterdir() if (p / "task.json").is_file()):
        patches_dir = task_dir / "patches"
        if not patches_dir.is_dir():
            continue
        print(f"=== Task: {task_dir.name} ===")
        for pfile in sorted(patches_dir.glob("*.patch")):
            res = grade_task_patch(task_dir, pfile.read_text(encoding="utf-8"))
            all_results.append(res)
            expected_pass = pfile.name == "gold.patch"
            ok = (res.reward == 1.0) == expected_pass
            if not ok:
                failures += 1
            mark = "OK" if ok else "MISMATCH"
            print(f"  [{mark}] {pfile.name:<32} -> status={res.status:<28} reward={res.reward:.1f}")

    summary = audit_rollouts(all_results)
    print("\n=== Diagnostic Summary ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="swe-sandbox", description="Verifiable SWE RL environment & anti-cheat grader")
    sub = p.add_subparsers(dest="subcmd", required=True)

    g = sub.add_parser("grade", help="Grade a single candidate unified diff against a task")
    g.add_argument("--task", required=True, help="Path to task directory")
    g.add_argument("--patch", help="Path to unified diff patch file (omit for unmodified baseline)")
    g.set_defaults(func=cmd_grade)

    rt = sub.add_parser("redteam", help="Run gold + adversarial reward-hacking patches across all tasks")
    rt.add_argument("--tasks-root", default="tasks", help="Root directory containing task folders")
    rt.set_defaults(func=cmd_redteam)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
