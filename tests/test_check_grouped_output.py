"""Grouped, run-order check output for CI logs."""

import subprocess
import sys
from pathlib import Path

from autolineage.checks import Violation
from autolineage.cli import format_violations

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "benchmarks" / "checks" / "cases"
CLI = [sys.executable, "-m", "autolineage.cli"]


def _violation(**kwargs):
    defaults = {
        "check": "row_conservation",
        "incident_refs": ("SF-002",),
        "operation": "filter",
        "source_file": "pipeline.py",
        "source_line": 10,
        "message": "rows 100 -> 50, baseline 100 -> 100",
        "order": 0,
    }
    defaults.update(kwargs)
    return Violation(**defaults)


def test_earliest_violation_prints_first_and_loop_collapses():
    early = _violation(
        source_file="real.py", source_line=3, message="rows 99 -> 1, baseline 99 -> 99", order=1,
    )
    loop = [
        _violation(
            source_file="loop.py", source_line=99,
            message="rows 10 -> 10, baseline 10 -> 9", order=50 + i,
        )
        for i in range(300)
    ]
    violations = [early] + loop
    body, truncated = format_violations(violations, max_groups=50)
    lines = [line for line in body.splitlines() if line.strip()]
    assert "real.py:3" in lines[0]
    assert any("×300" in line for line in lines)
    assert not truncated


def test_max_violations_limits_groups_and_reports_earliest():
    early = _violation(
        source_file="first.py", source_line=1, message="first problem", order=0,
    )
    others = [
        _violation(
            source_file=f"g{i}.py", source_line=i, message=f"issue {i}", order=10 + i,
        )
        for i in range(30)
    ]
    loop = [
        _violation(source_file="loop.py", source_line=40, message="same", order=100 + i)
        for i in range(300)
    ]
    violations = [early] + others + loop
    body, truncated = format_violations(violations, max_groups=20)
    lines = body.splitlines()
    assert truncated
    assert lines[0].startswith("row_conservation first.py:1")
    summary = lines[-1]
    assert "showing 20 of" in summary
    assert "331 violations" in summary
    assert "earliest: first.py:1" in summary


def test_cli_exit_code_unchanged_with_max_violations(tmp_path):
    baseline = tmp_path / "baseline.json"
    saved = subprocess.run(
        CLI + ["baseline", str(CASES / "repro_003_baseline.py"), "-o", str(baseline)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert saved.returncode == 0, saved.stderr
    checked = subprocess.run(
        CLI + ["check", str(CASES / "repro_003_fault.py"), "--baseline", str(baseline),
               "--max-violations", "5"],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert checked.returncode == 1