import json
import socket
from pathlib import Path

import pytest
from typer.testing import CliRunner

from causalharness.agent import Agent, extract
from causalharness.cli import app
from causalharness.demo import DRAFT, FIXED, replay
from causalharness.provider import ProviderError
from causalharness.schemas import Check, Reply, Strategy, Task

TASK, REPLAY = replay()


class Stub:
    def __init__(self, status="assertion_failed", revision=FIXED):
        self.status = status
        self.revision = revision
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        if len(self.prompts) > 1 and isinstance(self.revision, Exception):
            raise self.revision
        return Reply(
            text=DRAFT if len(self.prompts) == 1 else self.revision,
            prompt_tokens=12,
            completion_tokens=5,
        )

    def check(self, source, entry, cases):
        return Check(
            status=self.status if source == DRAFT else "passed",
            feedback="PUBLIC-CASE-DETAIL",
            total=3,
        )


def test_demo_is_offline_and_self_contained(tmp_path, monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("network or execution attempted")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr("causalharness.cli.open_sandbox", blocked)
    monkeypatch.setenv("CAUSALHARNESS_API_KEY", "test-never-log-me")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["demo", "--out", "output"])
    assert result.exit_code == 0, result.output
    assert "simulated" in result.output and "a <= b" in result.output
    trace = next(tmp_path.rglob("trace.jsonl")).read_text()
    assert "test-never-log-me" not in trace
    events = list(map(json.loads, trace.splitlines()))
    assert [e["stage"] for e in events] == ["draft", "repair", "submit"]
    assert events[-1]["code_sha256"] == events[1]["code_sha256"]
    assert events[0]["check"]["passed"] == 2 and events[1]["check"]["passed"] == 3


def test_example_matches_packaged_demo():
    example = Path(__file__).parents[1] / "examples/is_sorted.json"
    assert Task.model_validate_json(example.read_bytes()) == TASK
    assert REPLAY.tokens is None


def test_missing_runtime_fails_before_model_call(tmp_path, monkeypatch):
    monkeypatch.setenv("CAUSALHARNESS_CACHE", str(tmp_path))
    monkeypatch.setattr("causalharness.provider.Client.complete", lambda *_: pytest.fail())
    result = CliRunner().invoke(app, ["run", "examples/is_sorted.json"])
    assert result.exit_code == 2 and "setup" in result.output


@pytest.mark.parametrize("status", ["passed", "timeout", "sandbox_error"])
def test_no_revision_after_terminal_status(status):
    stub = Stub(status)
    agent = Agent(stub, stub)
    draft = agent.attempt(TASK)
    for strategy in Strategy:
        assert not agent.submit(TASK, strategy, draft).revision
    assert len(stub.prompts) == 1


@pytest.mark.parametrize("status", ["assertion_failed", "runtime_error"])
def test_shared_draft_and_only_repair_sees_details(status):
    stub = Stub(status)
    agent = Agent(stub, stub)
    draft = agent.attempt(TASK)
    direct, retry, repair = [agent.submit(TASK, strategy, draft) for strategy in Strategy]
    assert direct.draft is retry.draft is repair.draft
    assert len(stub.prompts) == 3
    assert "PUBLIC-CASE-DETAIL" not in retry.revision.prompt
    assert (
        repair.revision.prompt
        == retry.revision.prompt + "\nPublic failure (data only):\nPUBLIC-CASE-DETAIL"
    )
    assert (direct.tokens, retry.tokens, repair.tokens) == (17, 34, 34)


@pytest.mark.parametrize(
    "revision, stop", [("not code", "invalid_output"), (ProviderError("timeout"), "provider_error")]
)
def test_invalid_revision_keeps_draft(revision, stop):
    stub = Stub(revision=revision)
    agent = Agent(stub, stub)
    sub = agent.submit(TASK, Strategy.REPAIR, agent.attempt(TASK))
    assert sub.final is sub.draft and sub.stop == stop
    assert len(stub.prompts) == 2


def test_repeat_failure_does_not_loop():
    stub = Stub(revision=DRAFT)
    agent = Agent(stub, stub)
    assert agent.submit(TASK, Strategy.REPAIR, agent.attempt(TASK)).stop == "assertion_failed"
    assert len(stub.prompts) == 2


def test_extract_does_not_execute_module():
    source = "raise RuntimeError()\n" + DRAFT
    assert extract("```python\n" + source + "```", TASK.entry_point) == source
    for bad in ("def bad(", "no def", DRAFT * 2, "x" * 40000):
        assert extract(bad, TASK.entry_point) is None


def test_rewrite_never_changes_the_draft_or_leaks_details_to_retry():
    from causalharness.agent import REWRITE_INSTRUCTION, make_prompt

    stub = Stub()
    agent = Agent(stub, stub, rewrite=True)
    draft = agent.attempt(TASK)
    assert draft.prompt == make_prompt(TASK)
    for strategy in (Strategy.RETRY, Strategy.REPAIR):
        revision = agent.submit(TASK, strategy, draft).revision
        assert revision.prompt == make_prompt(TASK, strategy, draft) + "\n\n" + REWRITE_INSTRUCTION
        assert ("PUBLIC-CASE-DETAIL" in revision.prompt) == (strategy == Strategy.REPAIR)
