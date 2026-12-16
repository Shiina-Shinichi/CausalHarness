"""Portable local report. Embed only code, public diagnostics and counts."""

import json
from importlib.resources import files

from .experiment import Result
from .schemas import Strategy
from .trace import diff


def dashboard(summary: dict, results: list[Result], manifest: dict) -> str:
    experiment = manifest["experiment"]
    data = {"summary": summary, "model": experiment["plan"]["model_revision"], "tasks": []}
    for meta, result in zip(experiment["tasks"], results, strict=True):
        frozen = result.frozen
        task = {"id": frozen.task_id, "entry": meta["entry"], "arms": {}}
        for key in Strategy:
            sub = frozen.submission(key)
            task["arms"][key.value] = {
                **result.grades[key].model_dump(),
                "public": sub.final.status,
                "feedback": sub.final.check.feedback if sub.final.check else "",
                "calls": 1 + int(sub.revision is not None),
                "tokens": sub.tokens,
                "ms": sub.elapsed_ms,
                "stop": sub.stop,
                "code": sub.final.code or "",
                "diff": diff(sub),
            }
        data["tasks"].append(task)
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    template = files("causalharness").joinpath("report.html").read_text(encoding="utf-8")
    return template.replace("<!--RESULTS-->", payload)
