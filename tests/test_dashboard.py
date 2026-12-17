import shutil
import subprocess
from pathlib import Path

import pytest


def test_report_script_parses():
    """Coverage for JavaScript template edits; Node is present on CI runners."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for the report syntax check")
    page = Path("src/causalharness/report.html").read_text(encoding="utf-8")
    script = page.split("<script>")[1].split("</script>")[0]
    subprocess.run([node, "--check", "-"], input=script, text=True, check=True)


def test_published_view_matches_current_template():
    template = Path("src/causalharness/report.html").read_text(encoding="utf-8")
    page = Path("reports/pilot/report.html").read_text(encoding="utf-8")
    prefix, suffix = template.split("<!--RESULTS-->")
    assert page.startswith(prefix) and page.endswith(suffix)
