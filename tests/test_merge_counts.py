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


def _merge_record(rows_before, rows_after, unmatched, duplicated):
    from autolineage.core import TransformationRecord
    return TransformationRecord(
        library="pandas-transforms",
        category="transform",
        operation="merge",
        rows_before=rows_before,
        rows_after=rows_after,
        metadata={UNMATCHED: unmatched, DUPLICATED: duplicated},
    )


def test_merge_rate_comparison_growth_tolerance_and_zero_rows(tmp_path):
    """Merge diagnostics compare rates (per total left rows) with ROW_RATE_TOLERANCE."""
    # Steady 10% unmatched with 1% growth: 100/1000 -> 101/1010 must pass.
    base_unm = [_merge_record(1000, 1000, 100, 0)]
    cur_unm = [_merge_record(1010, 1010, 101, 0)]
    assert evaluate(cur_unm, base_unm) == []

    # Steady 10% duplicated with 1% growth: 100/1000 -> 101/1010 must pass.
    base_dup = [_merge_record(1000, 1100, 0, 100)]
    cur_dup = [_merge_record(1010, 1111, 0, 101)]
    assert evaluate(cur_dup, base_dup) == []

    # End-to-end left join with steady 10% unmatched and 1% growth must pass.
    growth_script = tmp_path / "growth_left.py"
    growth_script.write_text(
        "import pandas as pd, sys\n"
        "n = int(sys.argv[1])\n"
        "matched = int(sys.argv[2])\n"
        "left = pd.DataFrame({'id': range(n)})\n"
        "right = pd.DataFrame({'id': range(matched)})\n"
        "out = left.merge(right, on='id', how='left')\n",
        encoding="utf-8",
    )
    b_recs, err1 = capture_run(str(growth_script), argv=["1000", "900"])
    c_recs, err2 = capture_run(str(growth_script), argv=["1010", "909"])
    assert err1 is None and err2 is None
    assert evaluate(c_recs, b_recs) == []

    # End-to-end left join with steady 10% duplicated and 1% growth must pass.
    dup_script = tmp_path / "growth_dup.py"
    dup_script.write_text(
        "import pandas as pd, sys\n"
        "n = int(sys.argv[1])\n"
        "dups = int(sys.argv[2])\n"
        "left = pd.DataFrame({'id': range(n)})\n"
        "right = pd.DataFrame({'id': list(range(n)) + list(range(dups))})\n"
        "out = left.merge(right, on='id', how='left')\n",
        encoding="utf-8",
    )
    bd_recs, err_bd = capture_run(str(dup_script), argv=["1000", "100"])
    cd_recs, err_cd = capture_run(str(dup_script), argv=["1010", "101"])
    assert err_bd is None and err_cd is None
    assert evaluate(cd_recs, bd_recs) == []

    # Change of 1% or less passes (0/100 -> 1/100 and 10/100 -> 11/100).
    assert evaluate([_merge_record(100, 100, 1, 0)], [_merge_record(100, 100, 0, 0)]) == []
    assert evaluate([_merge_record(100, 100, 11, 0)], [_merge_record(100, 100, 10, 0)]) == []

    # Left join going from 0 to 20 unmatched out of 100 must fail.
    left_base, err3 = capture_run(str(growth_script), argv=["100", "100"])
    left_bad, err4 = capture_run(str(growth_script), argv=["100", "80"])
    assert err3 is None and err4 is None
    left_violations = evaluate(left_bad, left_base)
    assert len(left_violations) == 1
    assert "unmatched left rows 20, baseline 0" in left_violations[0].message

    # Zero left rows handled cleanly without ZeroDivisionError.
    assert evaluate([_merge_record(0, 0, 0, 0)], [_merge_record(0, 0, 0, 0)]) == []
    assert evaluate([_merge_record(0, 0, 0, 0)], [_merge_record(100, 100, 0, 0)]) == []
    assert evaluate([_merge_record(100, 100, 5, 0)], [_merge_record(0, 0, 0, 0)]) == []
