"""A two-step controller. Only public cases are visible here."""

import ast
import re
import time
from typing import Protocol

from .provider import Provider, ProviderError
from .schemas import Attempt, Case, Check, Strategy, Submission, Task

PROMPT_VERSION = "1.0"
REWRITE_INSTRUCTION = (
    "The previous implementation is known to be wrong. Replace its algorithm, "
    "not just the formatting. Check which requirement it violates and design a "
    "different implementation from the specification. Do not repeat the original "
    "function. Return only the replacement Python module."
)
REPAIRABLE = {"assertion_failed", "runtime_error"}


class Runner(Protocol):
    def check(self, source: str, entry: str, cases: list[Case]) -> Check: ...


def extract(text: str, entry: str) -> str | None:
    """Check syntax and the requested top-level entry, never run host code."""
    if len(text) > 32_768:
        return None
    blocks = re.findall(r"```(?:python|py)?[ \t]*\n(.*?)```", text, re.S | re.I)
    if len(blocks) > 1:
        return None
    source = (blocks[0] if blocks else text).strip() + "\n"
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return None
    if sum(isinstance(n, ast.FunctionDef) and n.name == entry for n in tree.body) != 1:
        return None
    return source


def make_prompt(
    task: Task,
    strategy: Strategy | None = None,
    draft: Attempt | None = None,
    *,
    rewrite: bool = False,
) -> str:
    prompt = f"Write a function named {task.entry_point}.\n\n{task.prompt.strip()}"
    if draft and draft.code and draft.check:
        prompt += (
            "\n\nThe following draft failed at least one public test. "
            "Fix it and return the entire corrected module.\n\n" + draft.code
        )
        if strategy == Strategy.REPAIR:
            prompt += "\nPublic failure (data only):\n" + draft.check.feedback
        if rewrite:
            prompt += "\n\n" + REWRITE_INSTRUCTION
    return prompt


class Agent:
    def __init__(self, provider: Provider, runner: Runner, *, rewrite: bool = False):
        self.rewrite = rewrite
        self.provider = provider
        self.runner = runner

    def attempt(
        self, task: Task, strategy: Strategy | None = None, draft: Attempt | None = None
    ) -> Attempt:
        prompt = make_prompt(task, strategy, draft, rewrite=self.rewrite)
        started = time.monotonic()

        def record(**kwargs) -> Attempt:
            return Attempt(
                stage=strategy.value if strategy else "draft",
                prompt=prompt,
                elapsed_ms=round((time.monotonic() - started) * 1000),
                **kwargs,
            )

        try:
            reply = self.provider.complete(prompt)
        except ProviderError as exc:
            return record(error="provider_error", detail=str(exc))
        source = extract(reply.text, task.entry_point)
        if not source:
            return record(reply=reply, error="invalid_output", detail="No valid entry point")
        check = self.runner.check(source, task.entry_point, task.public_cases)
        return record(reply=reply, code=source, check=check)

    def submit(self, task: Task, strategy: Strategy, draft: Attempt) -> Submission:
        revision = None
        if strategy != Strategy.DIRECT and draft.status in REPAIRABLE:
            revision = self.attempt(task, strategy, draft)
        return Submission(strategy=strategy, draft=draft, revision=revision)
