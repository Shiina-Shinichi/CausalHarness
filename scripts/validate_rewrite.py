"""Fresh validation. Cross failure detail and rewrite instruction on one shared draft."""

import argparse
import json
from pathlib import Path

from causalharness.agent import Agent
from causalharness.benchmark import Plan, load_items
from causalharness.cli import base_url, client
from causalharness.experiment import Frozen, identity, initialize, score
from causalharness.report import csv_text, rows_for, summarize
from causalharness.sandbox import open_sandbox
from causalharness.schemas import Strategy
from causalharness.trace import atomic, digest

CONFIG = Path("configs/validation/plan.toml")
CONDITIONS = ("original", "rewrite")


def validate(out: Path) -> None:
    plan = Plan.load(CONFIG)
    items = load_items(plan, CONFIG.with_name("public.json"))
    config = identity(plan, items, base_url())
    config["conditions"] = list(CONDITIONS)
    config["design_sha256"] = digest(Path(__file__).read_text(encoding="utf-8"))
    root, manifest = initialize(out, config, None)
    print("Run:", root)
    provider = client(plan.settings)
    frozen = {key: [] for key in CONDITIONS}
    with open_sandbox() as runner:
        agents = {k: Agent(provider, runner, rewrite=k == "rewrite") for k in CONDITIONS}
        for position, item in enumerate(items):
            task = item.task
            print(f"Generate {position + 1}/{len(items)}  {task.task_id}", flush=True)
            draft = agents["original"].attempt(task)
            order = (Strategy.RETRY, Strategy.REPAIR)
            if position % 2:
                order = order[::-1]
            for key in CONDITIONS if position % 4 < 2 else CONDITIONS[::-1]:
                agent = agents[key]
                revisions = {k.value: agent.submit(task, k, draft).revision for k in order}
                batch = Frozen(task_id=task.task_id, draft=draft, **revisions)
                atomic(root / key / f"{position:03d}.json", batch.model_dump_json())
                frozen[key].append(batch)

        print("All candidates frozen. Grading both conditions.", flush=True)
        rows = []
        codes = {}
        for key in CONDITIONS:
            results = [
                score(runner, item, batch) for item, batch in zip(items, frozen[key], strict=True)
            ]
            arm_rows = rows_for(results, manifest)
            summary = summarize(arm_rows)
            if not summary["complete"]:
                raise RuntimeError("Infrastructure error. No complete validation report.")
            for batch in frozen[key]:
                for strategy in Strategy:
                    code = batch.submission(strategy).final.code or ""
                    codes[digest(code)] = code
            for row in arm_rows:
                row.pop("trace")
                if key == "rewrite" and row["strategy"] == "direct":
                    continue
                rows.append({"condition": "shared" if row["strategy"] == "direct" else key, **row})
            print(key, {k: v["passed"] for k, v in summary["arms"].items()})
    atomic(root / "results.csv", csv_text(rows))
    atomic(root / "submissions.json", json.dumps(codes, indent=2) + "\n")
    config.pop("endpoint_sha256")
    atomic(root / "public-manifest.json", json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("runs/validation"))
    validate(parser.parse_args().out)
