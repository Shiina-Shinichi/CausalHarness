"""Local run artifacts. No transport headers, API keys or grading inputs."""

import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from difflib import unified_diff
from pathlib import Path
from uuid import uuid4

from .schemas import Submission


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]


def atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    tmp.replace(path)


def diff(submission: Submission) -> str:
    return "".join(
        unified_diff(
            (submission.draft.code or "").splitlines(keepends=True),
            (submission.final.code or "").splitlines(keepends=True),
            fromfile="draft.py",
            tofile="final.py",
        )
    )


def save_submission(directory: Path, sub: Submission, task_id: str, run: str, model: str) -> None:
    events = []
    meta = dict(task_id=task_id, strategy=sub.strategy, run_id=run, model=model)
    for attempt in [sub.draft, sub.revision]:
        if not attempt:
            continue
        events.append({**meta, **attempt.model_dump(), "code_sha256": digest(attempt.code or "")})
    events.append(
        {
            **meta,
            "stage": "submit",
            "stop": sub.stop,
            "selected": sub.final.stage,
            "code_sha256": digest(sub.final.code or ""),
        }
    )
    atomic(directory / "trace.jsonl", "".join(json.dumps(e) + "\n" for e in events))
    atomic(directory / "changes.diff", diff(sub))
    atomic(directory / "final.py.txt", sub.final.code or "")
