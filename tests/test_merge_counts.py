"""Pandas merge diagnostics count source row positions, not key values."""

import json
import subprocess
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import pytest

from autolineage.checks import capture_run, evaluate, load_run

ROOT = Path(__file__).resolve().parents[1]
UNMATCHED = "merge_unmatched_left_rows"
DUPLICATED = "merge_duplicated_left_rows"


@pytest.mark.parametrize(("setup", "join", "expected"), [
    (
        "left = pd.DataFrame({'id': [1, 1, 2]})\nright = pd.DataFrame({'id': [1, 1, 3]})",
        "pd.merge(left, right, 'outer')",
        (1, 2),
    ),
    (
        "left = pd.DataFrame(index=[1, 2, 3])\nright = pd.DataFrame(index=[1, 1, 3])",
        "left.merge(right, left_index=True, right_index=True)",
        (1, 1),
    ),
    (
        "left = pd.DataFrame({'id': [1, 2, 3]})\nright = pd.DataFrame({'id': [1, 2, 3]})",
        "left.merge(right, on='id')",
        (0, 0),
    ),
    (
        "left = pd.DataFrame({'id': [1.0, None, 3.0]})\nright = pd.DataFrame({'id': [1.0, None, None]})",
        "left.merge(right, on='id', how='left', indicator=True)",
        (1, 1),
    ),
    (
        "left = pd.DataFrame({'l': [1, 2]})\nright = pd.DataFrame({'r': [3, 4, 5]})",
        "pd.merge(left, right, how='cross')",
        (0, 4),
    ),
    (
        "left = pd.DataFrame({'l': [1, 2]})\nright = pd.DataFrame({'r': []}, dtype=int)",
        "pd.merge(left, right, how='cross')",
        (2, 0),
    ),
    (
        "left = pd.DataFrame({'id': []}, dtype=int)\nright = pd.DataFrame({'id': [3]})",
        "pd.merge(left, right, how='right')",
        (0, 0),
    ),
])
def test_merge_counts_original_left_row_positions(tmp_path, setup, join, expected):
    # Capture the actual result too, to check that the observer has no effect on
    # the merge or its options (such as a caller-provided indicator column).
    path = tmp_path / "merge.py"
    path.write_text(f"import pandas as pd\n{setup}\nresult = {join}\nprint(result.to_json(orient='split'))\n")
    ordinary = subprocess.check_output([sys.executable, str(path)], text=True)
    captured = StringIO()
    with redirect_stdout(captured):
        records, error = capture_run(str(path))
    assert error is None, error
    assert json.loads(captured.getvalue().strip().splitlines()[-1]) == json.loads(ordinary)
    merges = [rec for rec in records if rec.operation == "merge"]
    assert len(merges) == 1
    assert (merges[0].metadata[UNMATCHED], merges[0].metadata[DUPLICATED]) == expected


def test_balanced_merge_fails_cli_and_old_baseline_still_works(tmp_path):
    script = tmp_path / "merge.py"
    script.write_text(
        "import pandas as pd, sys\n"
        "left = pd.DataFrame({'id': [f'private-{n}' for n in range(100)]})\n"
        "ids = list(range(70)) + list(range(30)) if sys.argv[1] == 'balanced' else list(range(100))\n"
        "right = pd.DataFrame({'id': [f'private-{n}' for n in ids]})\n"
        "result = left.merge(right, on='id')\n"
        "assert len(result) == 100\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"
    cli = [sys.executable, "-m", "autolineage.cli"]
    subprocess.run(cli + ["baseline", str(script), "-o", str(baseline), "--", "good"],
                   cwd=ROOT, capture_output=True, check=True)
    text = baseline.read_text(encoding="utf-8")
    assert "private-" not in text
    records, _ = load_run(str(baseline))
    merge = next(rec for rec in records if rec.operation == "merge")
    assert (merge.metadata[UNMATCHED], merge.metadata[DUPLICATED]) == (0, 0)

    def check(mode):
        return subprocess.run(cli + ["check", str(script), "--baseline", str(baseline), "--", mode],
                              cwd=ROOT, capture_output=True, text=True)

    assert check("good").returncode == 0
    bad = check("balanced")
    assert bad.returncode == 1, bad.stdout + bad.stderr
    assert "unmatched left rows 30, baseline 0" in bad.stdout
    assert "duplicated left rows 30, baseline 0" in bad.stdout
    assert "1 violation(s)" in bad.stdout
    assert "private-" not in bad.stdout

    current, error = capture_run(str(script), argv=["balanced"])
    assert error is None, error
    assert evaluate(records, current) == []
    raw = json.loads(text)
    for record in raw["records"]:
        record["metadata"].pop(UNMATCHED, None)
        record["metadata"].pop(DUPLICATED, None)
    baseline.write_text(json.dumps(raw), encoding="utf-8")
    assert check("balanced").returncode == 0
