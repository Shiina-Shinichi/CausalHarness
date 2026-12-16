"""Compute paired counts from task-level grades. Never infer missing token counts."""

import csv
import io
import json
import math
import statistics
from collections import Counter
from pathlib import Path

from .dashboard import dashboard
from .experiment import INFRA, Result
from .schemas import Strategy
from .trace import atomic, digest


def rows_for(results: list[Result], manifest: dict) -> list[dict]:
    rows = []
    tasks = manifest["experiment"]["tasks"]
    for i, (task, result) in enumerate(zip(tasks, results, strict=True)):
        if task["id"] != result.frozen.task_id:
            raise ValueError("Unpaired result or wrong task order")
        for strategy in Strategy:
            sub = result.frozen.submission(strategy)
            grade = result.grades[strategy]
            rows.append(
                {
                    "task_id": task["id"],
                    "entry": task["entry"],
                    "strategy": strategy.value,
                    "public": sub.final.status,
                    "stop": sub.stop,
                    "selected": sub.final.stage,
                    "grade": grade.status,
                    "passed_cases": grade.passed,
                    "cases": grade.total,
                    "calls": 1 + int(sub.revision is not None),
                    "tokens": sub.tokens,
                    "elapsed_ms": sub.elapsed_ms,
                    "draft_sha256": digest(sub.draft.code or ""),
                    "final_sha256": digest(sub.final.code or ""),
                    "trace": f"task-{i:03d}/{strategy.value}/trace.jsonl",
                }
            )
    return rows


def summarize(rows: list[dict]) -> dict:
    if not rows:
        raise ValueError("No evaluation rows")
    grouped = {}
    actual_calls = actual_tokens = missing = 0
    for row in rows:
        key = row["strategy"]
        pair = grouped.setdefault(row["task_id"], {})
        if key in pair:
            raise ValueError("Duplicate strategy")
        pair[key] = row
    for pair in grouped.values():
        if set(pair) != set(Strategy) or len({r["draft_sha256"] for r in pair.values()}) != 1:
            raise ValueError("Each task requires three strategies sharing one draft")
        initial = pair[Strategy.DIRECT]
        actual_calls += 1
        if initial["tokens"] is None:
            missing += 1
        else:
            actual_tokens += initial["tokens"]
        for r in pair.values():
            if r["calls"] == 2:
                actual_calls += 1
                if r["tokens"] is None or initial["tokens"] is None:
                    missing += 1
                else:
                    actual_tokens += r["tokens"] - initial["tokens"]

    n = len(grouped)
    errors = sum(r["grade"] in INFRA or r["stop"] in INFRA for r in rows)
    summary = {
        "tasks": n,
        "complete": errors == 0,
        "incomplete_rows": errors,
        "recorded_calls": actual_calls,
        "recorded_tokens": None if missing else actual_tokens,
        "revised_tasks": sum(p[Strategy.REPAIR]["calls"] == 2 for p in grouped.values()),
    }
    if errors:
        return summary

    def passed(row):
        return row["grade"] == "passed"

    arms = {}
    for key in Strategy:
        arm = [p[key] for p in grouped.values()]
        latency = sorted(r["elapsed_ms"] for r in arm)
        transitions = Counter(
            ("pass" if passed(p[Strategy.DIRECT]) else "fail")
            + "_to_"
            + ("pass" if passed(p[key]) else "fail")
            for p in grouped.values()
            if p[key]["calls"] == 2
        )
        arms[key.value] = {
            "passed": sum(map(passed, arm)),
            "pass_pct": round(100 * sum(map(passed, arm)) / n, 2),
            "mean_calls": round(statistics.mean(r["calls"] for r in arm), 3),
            "mean_tokens": round(statistics.mean(r["tokens"] for r in arm), 2)
            if all(r["tokens"] is not None for r in arm)
            else None,
            "median_ms": statistics.median(latency),
            "p95_ms": latency[math.ceil(0.95 * n) - 1],
            "public_only": [r["task_id"] for r in arm if r["public"] == "passed" and not passed(r)],
            "transitions": {
                k: transitions[k]
                for k in ("fail_to_pass", "pass_to_fail", "pass_to_pass", "fail_to_fail")
            },
        }
    comparisons = {}
    for base in (Strategy.RETRY, Strategy.DIRECT):
        wins = [k for k, p in grouped.items() if passed(p[Strategy.REPAIR]) and not passed(p[base])]
        losses = [
            k for k, p in grouped.items() if passed(p[base]) and not passed(p[Strategy.REPAIR])
        ]
        comparisons["repair_vs_" + base] = {
            "wins": wins,
            "losses": losses,
            "ties": n - len(wins) - len(losses),
            "delta_pp": round(100 * (len(wins) - len(losses)) / n, 2),
        }
    return {**summary, "arms": arms, **comparisons}


def csv_text(rows: list[dict]) -> str:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def markdown(summary: dict) -> str:
    if not summary["complete"]:
        return f"# Incomplete evaluation\n\n{summary['incomplete_rows']} missing rows. Resume before comparing strategies.\n"
    n = summary["tasks"]
    lines = [
        "# HumanEval+ subset · paired results",
        "",
        f"{n} tasks · {summary['revised_tasks']} triggered revision · {summary['recorded_calls']} recorded model calls",
        "",
        "| Strategy | Passed | Calls/task | Tokens/task | Median (ms) | P95 (ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, arm in summary["arms"].items():
        tokens = arm["mean_tokens"] if arm["mean_tokens"] is not None else "n/a"
        lines.append(
            f"| {key} | {arm['passed']}/{n} | {arm['mean_calls']} | {tokens} | {arm['median_ms']} | {arm['p95_ms']} |"
        )
    for key in ["retry", "direct"]:
        comp = summary[f"repair_vs_{key}"]
        lines.extend(
            [
                "",
                f"Repair vs {key} · {len(comp['wins'])} wins, {len(comp['losses'])} losses, "
                f"{comp['ties']} ties ({comp['delta_pp']:+.2f} pp).",
            ]
        )
    lines.extend(
        [
            "",
            "Independent score uses the held-out additional inputs only. "
            "Latency includes generation and public checks, excluding final scoring. "
            "This is a custom slice, not an official leaderboard result.",
            "",
            "[Per-task rows](results.csv) · [Full counts](summary.json) · [Run manifest](manifest.json)",
        ]
    )
    return "\n".join(lines) + "\n"


def write_report(root: Path, results: list[Result], manifest: dict) -> dict:
    rows = rows_for(results, manifest)
    summary = summarize(rows)
    atomic(root / "results.csv", csv_text(rows))
    atomic(root / "summary.json", json.dumps(summary, indent=2) + "\n")
    atomic(root / "REPORT.md", markdown(summary))
    atomic(root / "report.html", dashboard(summary, results, manifest))
    return summary
