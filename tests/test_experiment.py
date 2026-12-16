import csv
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from causalharness.agent import Agent
from causalharness.assets import PYTHON
from causalharness.benchmark import DATASET, Item, Plan, independent_inputs, load_items
from causalharness.cli import app
from causalharness.experiment import evaluate, identity, initialize
from causalharness.provider import ProviderError
from causalharness.report import summarize, write_report
from causalharness.sandbox import ExecutionError
from causalharness.schemas import Case, Check, Reply, Settings, Task

PLAN = Plan(split="test", ids=[1, 2], model_revision="mock-1", settings=Settings(model="stub"))
ITEMS = [
    Item(
        Task(
            task_id=f"item/{n}",
            entry_point="f",
            prompt=f"Task {n}",
            public_cases=[Case(args=[0], expected=0)],
        ),
        "SECRET-REFERENCE",
        [[923456]],
    )
    for n in PLAN.ids
]


class Lab:
    """Two synthetic tasks. One repair helps, one publicly passing task fails."""

    def __init__(self):
        self.prompts = []
        self.events = []
        self.fail_provider = False
        self.fail_grade = False

    def complete(self, prompt):
        self.events.append("model")
        self.prompts.append(prompt)
        result = "1"
        if "Public failure" in prompt:
            if self.fail_provider:
                raise ProviderError("interrupted")
            result = "x"
        if "Task 2" in prompt:
            result = "0"
        return Reply(text=f"def f(x): return {result}", prompt_tokens=8, completion_tokens=2)

    def execute(self, source, entry, inputs):
        self.events.append("oracle")
        if self.fail_grade:
            raise ExecutionError("timeout", "reference interrupted")
        assert source == "SECRET-REFERENCE"
        return [{"value": args[0]} for args in inputs]

    def check(self, source, entry, cases):
        passed = "return x" in source or f"return {cases[0].expected}" in source
        return Check(
            status="passed" if passed else "assertion_failed",
            feedback="private" if cases[0].expected else "public",
            total=1,
            passed=int(passed),
        )


@pytest.fixture
def study(tmp_path):
    config = identity(PLAN, ITEMS, "http://model.test")
    root, manifest = initialize(tmp_path, config, None)
    lab = Lab()

    def run():
        results = evaluate(Agent(lab, lab), lab, ITEMS, root, manifest)
        return write_report(root, results, manifest)

    return lab, root, manifest, run


def test_generate_before_grading_and_trace_integrity(study):
    lab, root, manifest, run = study
    summary = run()
    html = (root / "report.html").read_text()
    assert "SECRET-REFERENCE" not in html and "923456" not in html
    assert "Public failure (data only)" not in html
    assert lab.events == ["model"] * 4 + ["oracle"] * 2
    assert all("923456" not in p and "SECRET-REFERENCE" not in p for p in lab.prompts)
    assert summary["complete"] and summary["recorded_calls"] == 4
    assert summary["recorded_tokens"] == 40
    assert summary["arms"]["direct"]["mean_tokens"] == 10
    assert summary["arms"]["repair"]["mean_tokens"] == 15
    assert summary["arms"]["repair"]["public_only"] == ["item/2"]
    assert summary["repair_vs_retry"]["delta_pp"] == 50
    assert summary["repair_vs_retry"]["wins"] == ["item/1"]
    assert summary["arms"]["repair"]["transitions"]["fail_to_pass"] == 1
    rows = list(csv.DictReader((root / "results.csv").read_text().splitlines()))
    assert len(rows) == 6
    for row in rows:
        trace = (root / row["trace"]).read_text()
        assert "923456" not in trace and "private" not in trace
        assert json.loads(trace.splitlines()[-1])["code_sha256"] == row["final_sha256"]
    assert initialize(root.parent, manifest["experiment"], root)[0] == root
    assert run() == summary and len(lab.events) == 6
    with pytest.raises(ValueError, match="Resume refused"):
        initialize(root.parent, identity(PLAN, ITEMS, "http://another.test"), root)
    other = PLAN.model_copy(update={"model_revision": "new-weights"})
    with pytest.raises(ValueError, match="Resume refused"):
        initialize(root.parent, identity(other, ITEMS, "http://model.test"), root)


@pytest.mark.parametrize("failure, expected_calls", [("fail_grade", 4), ("fail_provider", 5)])
def test_recovery_does_not_repeat_good_calls(study, failure, expected_calls):
    lab, root, manifest, run = study
    setattr(lab, failure, True)
    summary = run()
    assert not summary["complete"] and "arms" not in summary
    assert "Incomplete" in (root / "REPORT.md").read_text()
    setattr(lab, failure, False)
    assert run()["complete"] and len(lab.prompts) == expected_calls


def test_mixed_regression_and_missing_tokens():
    rows = []
    for k, outcome, cost in [
        ("direct", "passed", 10),
        ("retry", "passed", 20),
        ("repair", "timeout", None),
    ]:
        rows.append(
            dict(
                task_id="task",
                draft_sha256="x",
                strategy=k,
                grade=outcome,
                stop="runtime_error",
                public="runtime_error",
                calls=1 if k == "direct" else 2,
                tokens=cost,
                elapsed_ms=9,
            )
        )
    stats = summarize(rows)
    assert stats["recorded_tokens"] is None and stats["arms"]["repair"]["mean_tokens"] is None
    assert stats["arms"]["repair"]["transitions"]["pass_to_fail"] == 1
    assert stats["repair_vs_retry"]["losses"] == ["task"]
    with pytest.raises(ValueError):
        summarize(rows[:-1])
    with pytest.raises(ValueError):
        summarize(rows + rows)
    rows[1]["draft_sha256"] = "different"
    with pytest.raises(ValueError):
        summarize(rows)


def test_exclude_visible_and_duplicate_cases():
    data = {"base_input": [[1]], "plus_input": [[1], [2], [3], [3], [4]]}
    assert independent_inputs(data, [Case(args=[2], expected=2)]) == [[3], [4]]


def test_split_frozen():
    dev = Plan.load(Path("configs/dev.toml"))
    pilot = Plan.load(Path("configs/pilot.toml"))
    assert (len(dev.ids), len(pilot.ids)) == (10, 30)
    assert not set(dev.ids).intersection(pilot.ids)
    assert set(map(int, json.loads(Path("configs/public.json").read_bytes()))) == set(
        dev.ids + pilot.ids
    )
    if DATASET.path.is_file():
        items = load_items(pilot, Path("configs/public.json"))
        assert sum(len(i.inputs) for i in items) == 26722


def test_cli_fixture_through_real_grader(tmp_path, monkeypatch):
    if not DATASET.path.is_file() or not PYTHON.path.is_file():
        pytest.skip("causalharness setup --benchmark required")
    plan = tmp_path / "small.toml"
    plan.write_text('ids=[16]\nsplit="tiny"\nmodel_revision="fixture"\n[settings]\nmodel="fixture"')
    (tmp_path / "public.json").write_bytes(Path("configs/public.json").read_bytes())

    def complete(self, prompt):
        return Reply(text="def count_distinct_characters(string): return len(set(string.lower()))")

    monkeypatch.setattr("causalharness.provider.Client.complete", complete)
    monkeypatch.delenv("CAUSALHARNESS_API_KEY", raising=False)
    result = CliRunner().invoke(app, ["eval", "--config", str(plan), "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(next(tmp_path.rglob("summary.json")).read_text())
    assert data["recorded_calls"] == 1 and data["arms"]["direct"]["passed"] == 1


def test_dashboard_cannot_break_out_of_script(study):
    lab, root, manifest, run = study
    manifest["experiment"]["plan"]["model_revision"] = "</script><img src=x>"
    run()
    html = (root / "report.html").read_text()
    assert "<img src=x>" not in html
    assert r"\u003c/script>" in html
    assert "innerHTML" not in html
