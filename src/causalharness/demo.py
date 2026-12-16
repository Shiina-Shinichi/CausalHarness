"""Fixed responses and public checks only. Never evaluates code or uses HTTP."""

from importlib.resources import files

from .agent import Agent
from .sandbox import failure
from .schemas import Case, Check, Reply, Strategy, Submission, Task

DRAFT = "def is_sorted(xs):\n    return all(a < b for a, b in zip(xs, xs[1:]))\n"
FIXED = DRAFT.replace("a < b", "a <= b")


class Fixture:
    def __init__(self):
        self.replies = iter([DRAFT, FIXED])

    def complete(self, prompt: str) -> Reply:
        return Reply(text=next(self.replies))

    def check(self, source: str, entry: str, cases: list[Case]) -> Check:
        if source == DRAFT:
            return Check(
                status="assertion_failed", passed=2, total=3, feedback=failure(cases[2], False)
            )
        if source != FIXED:
            raise ValueError("Unknown replay response")
        return Check(status="passed", passed=3, total=3)


def replay() -> tuple[Task, Submission]:
    task = Task.model_validate_json(files("causalharness").joinpath("is_sorted.json").read_bytes())
    fixture = Fixture()
    agent = Agent(fixture, fixture)
    return task, agent.submit(task, Strategy.REPAIR, agent.attempt(task))
