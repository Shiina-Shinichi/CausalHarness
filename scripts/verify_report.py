"""Reconcile the public CSV, code hashes, embedded HTML data and summary offline."""

import argparse
import csv
import json
from pathlib import Path

from causalharness.benchmark import Plan, load_items, reference_cases
from causalharness.report import summarize
from causalharness.sandbox import open_sandbox
from causalharness.trace import digest


def verify(root: Path) -> list[dict]:
    manifest = json.loads((root / "manifest.json").read_bytes())
    tasks = manifest["experiment"]["tasks"]
    summary = json.loads((root / "summary.json").read_bytes())
    html = (root / "report.html").read_text(encoding="utf-8")
    payload = html.split('<script type="application/json" id="data">', 1)[1].split("</script>", 1)[
        0
    ]
    embedded = json.loads(payload)
    with (root / "results.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not (len(rows) == 3 * len(tasks) == 3 * len(embedded["tasks"])):
        raise ValueError("Unexpected number of tasks")
    for i, row in enumerate(rows):
        expected = tasks[i // 3]
        task = embedded["tasks"][i // 3]
        for key in ["calls", "elapsed_ms", "passed_cases", "cases", "tokens"]:
            row[key] = int(row[key]) if row[key] else None
        arm = task["arms"][row["strategy"]]
        if not (
            row["task_id"] == expected["id"] == task["id"]
            and row["entry"] == expected["entry"] == task["entry"]
            and row["grade"] == arm["status"]
            and row["passed_cases"] == arm["passed"]
            and row["cases"] == expected["independent_cases"] == arm["total"]
            and row["draft_sha256"] == digest(task["arms"]["direct"]["code"])
            and row["final_sha256"] == digest(arm["code"])
            and row["stop"] == arm["stop"]
            and row["public"] == arm["public"]
            and row["elapsed_ms"] == arm["ms"]
            and row["calls"] == arm["calls"]
            and row["tokens"] == arm["tokens"]
        ):
            raise ValueError(f"Mismatch on CSV row {i + 2}")
    if not (summarize(rows) == summary == embedded["summary"]):
        raise ValueError("Statistics do not agree")
    print(f"Verified {len(tasks)} tasks, {len(rows)} submissions and the published summary.")
    return embedded["tasks"]


def rescore(tasks: list[dict], exploration: list[dict]) -> None:
    plan = Plan.load(Path("configs/pilot.toml"))
    items = load_items(plan, Path("configs/public.json"))
    count = 0
    with open_sandbox() as sandbox:
        for item, result in zip(items, tasks, strict=True):
            if (result["id"], result["entry"]) != (item.task.task_id, item.task.entry_point):
                raise ValueError("Wrong task list")
            cases = reference_cases(sandbox, item)
            for key, arm in result["arms"].items():
                if not arm["code"] and arm["status"] == "invalid_output":
                    continue
                checked = sandbox.check(arm["code"], item.task.entry_point, cases)
                if (checked.status, checked.passed, checked.total) != (
                    arm["status"],
                    arm["passed"],
                    arm["total"],
                ):
                    raise ValueError(
                        f"Different outcome for {item.task.task_id}/{key}: {checked.status}"
                    )
                count += 1
            for record in exploration:
                if record["task_id"] != item.task.task_id:
                    continue
                check = sandbox.check(record["submitted"], item.task.entry_point, cases)
                if {"status": check.status, "passed": check.passed, "total": check.total} != record[
                    "grade"
                ]:
                    raise ValueError(f"Exploration grade mismatch on {record['task_id']}")
    print(f"Re-scored {len(exploration)} exploratory submissions.")
    print(f"Re-scored {count} submissions in fresh WASI instances without a model.")


def verify_exploration(tasks: list[dict], path: Path) -> list[dict]:
    drafts = {
        t["id"]: digest(t["arms"]["direct"]["code"])
        for t in tasks
        if t["arms"]["repair"]["calls"] == 2
    }
    rows = json.loads(path.read_bytes())["outcomes"]
    keys = {(tid, strategy) for tid in drafts for strategy in ("retry", "repair")}
    if len(rows) != len(keys) or {(r["task_id"], r["strategy"]) for r in rows} != keys:
        raise ValueError("Invalid exploration pairs")
    for r in rows:
        draft = drafts[r["task_id"]]
        if draft != r["draft_sha256"] or r["changed"] != (digest(r["submitted"]) != draft):
            raise ValueError("Exploration draft mismatch")
    print(f"Verified {len(rows)} exploratory revisions.")
    return rows


def verify_validation(root: Path) -> tuple[list[dict], dict[str, str]]:
    manifest = json.loads((root / "public-manifest.json").read_bytes())
    tasks = {t["id"]: t for t in manifest["experiment"]["tasks"]}
    codes = json.loads((root / "submissions.json").read_bytes())
    for sha, code in codes.items():
        if digest(code) != sha:
            raise ValueError(f"Submission hash mismatch: {sha}")
    with (root / "results.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != 5 * len(tasks):
        raise ValueError("Unexpected number of validation rows")
    plan = Plan.load(Path("configs/validation/plan.toml"))
    if list(tasks) != [f"HumanEval/{n}" for n in plan.ids] or len(tasks) != len(
        manifest["experiment"]["tasks"]
    ):
        raise ValueError("Validation task list differs from the frozen plan")
    expected = {("shared", "direct")} | {
        (c, s) for c in ("original", "rewrite") for s in ("retry", "repair")
    }
    if {(r["task_id"], r["condition"], r["strategy"]) for r in rows} != {
        (tid, c, s) for tid in tasks for c, s in expected
    }:
        raise ValueError("Missing, duplicate or unknown validation arm")
    direct_sha = {}
    for row in rows:
        meta = tasks[row["task_id"]]
        if row["entry"] != meta["entry"] or int(row["cases"]) != meta["independent_cases"]:
            raise ValueError(f"Metadata mismatch on {row['task_id']}")
        if row["draft_sha256"] not in codes or row["final_sha256"] not in codes:
            raise ValueError(f"Missing submission source on {row['task_id']}")
        if row["condition"] == "shared" and row["strategy"] == "direct":
            if row["draft_sha256"] != row["final_sha256"]:
                raise ValueError(f"Direct row mutated draft on {row['task_id']}")
            direct_sha[row["task_id"]] = row["draft_sha256"]
    if len(direct_sha) != len(tasks) or any(
        r["draft_sha256"] != direct_sha[r["task_id"]] for r in rows
    ):
        raise ValueError("Shared draft mismatch across validation arms")
    print(f"Verified {len(tasks)} held-out validation tasks and {len(rows)} crossed rows.")
    return rows, codes


def rescore_validation(rows: list[dict], codes: dict[str, str]) -> None:
    plan = Plan.load(Path("configs/validation/plan.toml"))
    items = {
        item.task.task_id: item for item in load_items(plan, Path("configs/validation/public.json"))
    }
    checked_cache: dict[tuple[str, str], tuple[str, int, int]] = {}
    with open_sandbox() as sandbox:
        cases_by_task = {tid: reference_cases(sandbox, item) for tid, item in items.items()}
        for row in rows:
            tid = row["task_id"]
            sha = row["final_sha256"]
            key = (tid, sha)
            if key not in checked_cache:
                res = sandbox.check(codes[sha], items[tid].task.entry_point, cases_by_task[tid])
                checked_cache[key] = (res.status, res.passed, res.total)
            if checked_cache[key] != (row["grade"], int(row["passed_cases"]), int(row["cases"])):
                raise ValueError(
                    f"Different validation outcome for {tid}/{row['condition']}/{row['strategy']}"
                )
    print(
        f"Re-scored {len(checked_cache)} distinct validation submissions in fresh WASI instances."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rescore", action="store_true", help="Re-run published candidates in WASI"
    )
    options = parser.parse_args()
    tasks = verify(Path("reports/pilot"))
    val_rows, val_codes = verify_validation(Path("reports/validation"))
    exploration = verify_exploration(tasks, Path("reports/exploration/rewrite.json"))
    if options.rescore:
        rescore(tasks, exploration)
        rescore_validation(val_rows, val_codes)
