"""Prepare a reviewable report without exporting prompts or raw responses.

Usage: uv run python scripts/export_pilot.py runs/pilot/<run_id> reports/pilot
"""

import argparse
import json
from pathlib import Path

from causalharness.benchmark import Plan
from causalharness.dashboard import dashboard
from causalharness.experiment import Result
from causalharness.report import csv_text, markdown, rows_for, summarize
from causalharness.trace import atomic


def export(root: Path, destination: Path):
    manifest = json.loads((root / "manifest.json").read_bytes())
    experiment = manifest["experiment"]
    if Plan.model_validate(experiment["plan"]) != Plan.load(Path("configs/pilot.toml")):
        raise ValueError("This exporter requires the published pilot plan")
    results = [
        Result.model_validate_json((root / f"task-{i:03d}" / "result.json").read_bytes())
        for i in range(len(experiment["tasks"]))
    ]
    rows = rows_for(results, manifest)
    summary = summarize(rows)
    if not summary["complete"] or summary != json.loads((root / "summary.json").read_bytes()):
        raise ValueError("Independent summary check failed")
    for row in rows:
        row.pop("trace")
    experiment.pop("endpoint_sha256")
    # All files below still require human inspection, especially generated source.
    destination.mkdir(parents=True, exist_ok=False)
    atomic(destination / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    atomic(destination / "summary.json", json.dumps(summary, indent=2) + "\n")
    atomic(destination / "results.csv", csv_text(rows))
    atomic(destination / "REPORT.md", markdown(summary))
    atomic(destination / "report.html", dashboard(summary, results, manifest))
    print("Review code and public tool diagnostics before publishing", destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("destination", type=Path)
    options = parser.parse_args()
    export(options.run, options.destination)
