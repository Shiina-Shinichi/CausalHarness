"""A fixed HumanEval+ slice. No evaluator or reference code runs on the host."""

import gzip
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator

from .assets import Asset
from .sandbox import ExecutionError, Sandbox
from .schemas import Case, Check, Record, Settings, Task

DATASET = Asset(
    "HumanEvalPlus-0.1.10.jsonl.gz",
    "https://github.com/evalplus/humanevalplus_release/releases/download/"
    "v0.1.10/HumanEvalPlus.jsonl.gz",
    "272720b90ac375502c8ed23cd791c2a93dfb22a911641a494da74a426c09f101",
)


class Plan(Record):
    split: str = Field(pattern=r"^[a-zA-Z0-9_-]+$")
    ids: list[int] = Field(min_length=1)
    model_revision: str = Field(min_length=1, max_length=200)
    settings: Settings
    rewrite: bool = False

    @field_validator("ids")
    @classmethod
    def unique(cls, ids: list[int]) -> list[int]:
        if len(set(ids)) != len(ids) or any(i < 0 for i in ids):
            raise ValueError("IDs must be unique and nonnegative")
        return ids

    @classmethod
    def load(cls, path: Path) -> "Plan":
        return cls.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class Item:
    task: Task
    reference: str
    inputs: list[list]


class Grade(Record):
    status: Literal[
        "passed",
        "assertion_failed",
        "runtime_error",
        "timeout",
        "invalid_output",
        "sandbox_error",
        "unavailable",
    ]
    passed: int
    total: int


def independent_inputs(row: dict, public: list[Case]) -> list[list]:
    # Python equality intentionally also catches numeric aliases (1, 1.0).
    excluded = row["base_input"] + [c.args for c in public]
    unique = {}
    for args in row["plus_input"]:
        if args not in excluded:
            unique.setdefault(json.dumps(args, sort_keys=True), args)
    return list(unique.values())


def load_items(plan: Plan, public_path: Path) -> list[Item]:
    public = json.loads(public_path.read_bytes())
    data = gzip.decompress(DATASET.read()).splitlines()
    rows = {r["task_id"]: r for r in map(json.loads, data)}
    items = []
    for number in plan.ids:
        task_id = f"HumanEval/{number}"
        if str(number) not in public or task_id not in rows:
            raise ValueError(f"Missing public examples or unknown task {task_id}")
        row = rows[task_id]
        if row["atol"] or number == 32:
            raise ValueError(f"{task_id} requires a non-exact oracle")
        cases = [Case(args=args, expected=value) for args, value in public[str(number)]]
        task = Task(
            task_id=task_id,
            entry_point=row["entry_point"],
            prompt=row["prompt"],
            public_cases=cases,
        )
        inputs = independent_inputs(row, cases)
        if not inputs:
            raise ValueError(f"No independent cases for {task_id}")
        items.append(Item(task, row["prompt"] + row["canonical_solution"], inputs))
    return items


def reference_cases(runner: Sandbox, item: Item) -> list[Case]:
    """Generate the oracle in a different instance, once per task."""
    outputs = runner.execute(item.reference, item.task.entry_point, item.inputs)
    if any("error" in row for row in outputs):
        raise ExecutionError("sandbox_error", "reference failed")
    return [
        Case(args=args, expected=row["value"])
        for args, row in zip(item.inputs, outputs, strict=True)
    ]


def grade(check: Check) -> Grade:
    # Do not store any failing independent input or expected value in traces.
    return Grade(status=check.status, passed=check.passed, total=check.total)
