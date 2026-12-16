"""Generate every candidate first, then grade only the immutable submissions."""

import json
import platform
import subprocess
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

from .agent import PROMPT_VERSION, Agent
from .assets import PYTHON
from .benchmark import DATASET, Grade, Item, Plan, grade, reference_cases
from .provider import SYSTEM
from .sandbox import ExecutionError, Sandbox
from .schemas import Attempt, Record, Strategy, Submission
from .trace import atomic, digest, run_id, save_submission

INFRA = {"provider_error", "sandbox_error", "unavailable"}


class Frozen(Record):
    task_id: str
    draft: Attempt
    retry: Attempt | None
    repair: Attempt | None

    def submission(self, strategy: Strategy) -> Submission:
        revision = {Strategy.DIRECT: None, Strategy.RETRY: self.retry, Strategy.REPAIR: self.repair}
        return Submission(strategy=strategy, draft=self.draft, revision=revision[strategy])


class Result(Record):
    frozen: Frozen
    grades: dict[Strategy, Grade]


def identity(plan: Plan, items: list[Item], endpoint: str) -> dict:
    modules = ["agent", "guest", "provider", "sandbox", "benchmark", "experiment", "schemas"]
    sources = [Path(__file__).with_name(f"{m}.py").read_text(encoding="utf-8") for m in modules]
    return {
        "plan": plan.model_dump(),
        "source_sha256": digest("\n".join(sources)),
        "endpoint_sha256": digest(endpoint.rstrip("/")),
        "system": SYSTEM,
        "prompt_version": PROMPT_VERSION,
        "dataset_sha256": DATASET.sha256,
        "runtime_sha256": PYTHON.sha256,
        "wasmtime": version("wasmtime"),
        "tasks": [
            {
                "id": item.task.task_id,
                "entry": item.task.entry_point,
                "public_sha256": digest(item.task.model_dump_json()),
                "independent_cases": len(item.inputs),
            }
            for item in items
        ],
    }


def revision() -> str | None:
    root = Path(__file__).resolve().parents[2]
    if not (root / ".git").exists():
        return None
    try:
        return subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def initialize(out: Path, config: dict, resume: Path | None) -> tuple[Path, dict]:
    if resume is not None:
        manifest = json.loads((resume / "manifest.json").read_bytes())
        if manifest["experiment"] != config:
            raise ValueError("Resume refused: model, endpoint, tasks or execution code changed")
        return resume, manifest
    uid = run_id()
    root = out / uid
    root.mkdir(parents=True, exist_ok=False)
    manifest = {
        "run_id": uid,
        "experiment": config,
        "git_commit": revision(),
        "python": platform.python_version(),
        "platform": platform.system(),
        "architecture": platform.machine(),
    }
    atomic(root / "manifest.json", json.dumps(manifest, indent=2))
    return root, manifest


def generate(agent: Agent, item: Item, previous: Frozen | None, index: int) -> Frozen:
    task = item.task
    if previous and previous.task_id != task.task_id:
        raise ValueError("Checkpoint task mismatch")
    if previous and previous.draft.status not in INFRA:
        draft = previous.draft
    else:
        draft = agent.attempt(task)
        previous = None
    # Counterbalance the order of the two revisions across tasks.
    order = [Strategy.RETRY, Strategy.REPAIR]
    if index % 2:
        order.reverse()
    revisions = {}
    for strategy in order:
        cached = previous.submission(strategy) if previous else None
        if cached and cached.stop not in INFRA:
            revisions[strategy.value] = cached.revision
        else:
            revisions[strategy.value] = agent.submit(task, strategy, draft).revision
    return Frozen(task_id=task.task_id, draft=draft, **revisions)


def score(runner: Sandbox, item: Item, frozen: Frozen) -> Result:
    total = len(item.inputs)
    pending = Grade(status="unavailable", passed=0, total=total)
    grades = {}
    by_code = {}
    try:
        cases = reference_cases(runner, item)
    except ExecutionError:
        return Result(frozen=frozen, grades=dict.fromkeys(Strategy, pending))
    for strategy in Strategy:
        sub = frozen.submission(strategy)
        source = sub.final.code
        if sub.stop in INFRA:
            grades[strategy] = pending
        elif not source:
            grades[strategy] = Grade(status="invalid_output", passed=0, total=total)
        else:
            if source not in by_code:
                by_code[source] = grade(runner.check(source, item.task.entry_point, cases))
            grades[strategy] = by_code[source]
    return Result(frozen=frozen, grades=grades)


def evaluate(
    agent: Agent,
    runner: Sandbox,
    items: list[Item],
    root: Path,
    manifest: dict,
    progress: Callable[[str], None] = print,
) -> list[Result]:
    uid = manifest["run_id"]
    model = manifest["experiment"]["plan"]["settings"]["model"]
    queue = []
    for i, item in enumerate(items):
        folder = root / f"task-{i:03d}"
        checkpoint = folder / "frozen.json"
        previous = (
            Frozen.model_validate_json(checkpoint.read_bytes()) if checkpoint.exists() else None
        )
        progress(f"Generate {i + 1:02d}/{len(items)}  {item.task.task_id}  {item.task.entry_point}")
        batch = generate(agent, item, previous, i)
        for strategy in Strategy:
            save_submission(
                folder / strategy.value, batch.submission(strategy), batch.task_id, uid, model
            )
        atomic(checkpoint, batch.model_dump_json())
        queue.append((item, folder, batch))

    # All candidates exist on disk before the first reference solution runs.
    results = []
    for i, (item, folder, frozen) in enumerate(queue):
        progress(f"Grade    {i + 1:02d}/{len(queue)}  {frozen.task_id}")
        checkpoint = folder / "result.json"
        result = (
            Result.model_validate_json(checkpoint.read_bytes()) if checkpoint.exists() else None
        )
        if (
            not result
            or result.frozen != frozen
            or set(result.grades) != set(Strategy)
            or any(g.status in INFRA for g in result.grades.values())
        ):
            result = score(runner, item, frozen)
            atomic(checkpoint, result.model_dump_json())
        results.append(result)
    return results
