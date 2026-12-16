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


def rescore(tasks: list[dict]) -> None:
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
    print(f"Re-scored {count} submissions in fresh WASI instances without a model.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rescore", action="store_true", help="Re-run published candidates in WASI"
    )
    options = parser.parse_args()
    tasks = verify(Path("reports/pilot"))
    if options.rescore:
        rescore(tasks)
