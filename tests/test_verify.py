import csv
import shutil
from pathlib import Path

import pytest


def test_duplicate_cannot_replace_missing_validation_arm(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    from verify_report import verify_validation

    root = tmp_path / "validation"
    shutil.copytree("reports/validation", root)
    rows, _ = verify_validation(root)
    source, target = [
        i
        for i, r in enumerate(rows)
        if r["task_id"] == "HumanEval/110" and r["strategy"] == "retry"
    ]
    rows[target] = rows[source]
    with (root / "results.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="validation arm"):
        verify_validation(root)
