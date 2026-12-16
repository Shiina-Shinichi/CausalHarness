"""Exploratory follow-up on the original public failures. No new drafts."""

import argparse
import json
from pathlib import Path

from verify_report import verify

from causalharness.agent import REPAIRABLE, REWRITE_INSTRUCTION, Agent, make_prompt
from causalharness.benchmark import Plan, load_items
from causalharness.cli import client
from causalharness.experiment import INFRA, Frozen, score
from causalharness.sandbox import open_sandbox
from causalharness.schemas import Attempt, Strategy
from causalharness.trace import atomic, digest, run_id


def run(out: Path):
    original = verify(Path("reports/pilot"))
    plan = Plan.load(Path("configs/pilot.toml"))
    items = load_items(plan, Path("configs/public.json"))
    pairs = []
    root = out / run_id()
    print(f"Run: {root}")
    with open_sandbox() as sandbox:
        agent = Agent(client(plan.settings), sandbox, rewrite=True)
        for i, (item, published) in enumerate(zip(items, original, strict=True)):
            direct = published["arms"]["direct"]
            if direct["public"] not in REPAIRABLE:
                continue
            task = item.task
            if task.task_id != published["id"]:
                raise ValueError("Unexpected task order")
            code = direct["code"]
            check = sandbox.check(code, task.entry_point, task.public_cases)
            if check.status != direct["public"] or check.feedback != direct["feedback"]:
                raise ValueError("Public failure did not reproduce")
            print("Revising", task.task_id)
            draft = Attempt(
                stage="draft",
                code=code,
                check=check,
                prompt=make_prompt(task),
                elapsed_ms=direct["ms"],
            )
            order = [Strategy.RETRY, Strategy.REPAIR]
            if i % 2:
                order.reverse()
            revised = {k.value: agent.submit(task, k, draft).revision for k in order}
            frozen = Frozen(task_id=task.task_id, draft=draft, **revised)
            if any(frozen.submission(k).stop in INFRA for k in order):
                raise RuntimeError("Incomplete generation")
            atomic(root / f"task-{i:03d}.json", frozen.model_dump_json())
            pairs.append((item, frozen))
        outputs = []
        for item, frozen in pairs:
            result = score(sandbox, item, frozen)
            for key in (Strategy.RETRY, Strategy.REPAIR):
                sub = frozen.submission(key)
                grade = result.grades[key]
                if grade.status in INFRA:
                    raise RuntimeError("Incomplete grade")
                outputs.append(
                    dict(
                        task_id=item.task.task_id,
                        strategy=key.value,
                        draft_sha256=digest(frozen.draft.code),
                        submitted=sub.final.code,
                        changed=sub.final.code != frozen.draft.code,
                        stop=sub.stop,
                        public=sub.final.status,
                        revision_tokens=sub.revision.reply.tokens,
                        grade=grade.model_dump(),
                    )
                )
    public = dict(
        instruction=REWRITE_INSTRUCTION,
        model_revision=plan.model_revision,
        settings=plan.settings.model_dump(),
        outcomes=outputs,
    )
    atomic(root / "rewrite.json", json.dumps(public, indent=2) + "\n")
    print(f"Saved {len(outputs)} follow-up submissions to {root}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("runs/rewrite"))
    run(parser.parse_args().out)
