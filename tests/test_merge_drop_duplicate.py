"""Tests for issue #43: merge unmatched-row and duplicated-row conservation."""

import json

import pandas as pd

from autolineage.checks import capture_run, evaluate
from autolineage.cli import main as cli_main


def test_repro_merge_drops_and_duplicates_equally_fails_check(tmp_path, capsys):
    """Exact issue #43 repro: 0..99 merged with [0..69]+[0..29] must fail `check`."""
    good = tmp_path / "good.py"
    good.write_text(
        "import pandas as pd\n"
        "left = pd.DataFrame({'id': list(range(100)), 'v': list(range(100))})\n"
        "right = pd.DataFrame({'id': list(range(100)), 'w': list(range(100))})\n"
        "out = left.merge(right, on='id', how='inner')\n",
        encoding="utf-8",
    )
    bad = tmp_path / "bad.py"
    bad.write_text(
        "import pandas as pd\n"
        "left = pd.DataFrame({'id': list(range(100)), 'v': list(range(100))})\n"
        "right = pd.DataFrame({'id': list(range(70)) + list(range(30)), 'w': list(range(100))})\n"
        "out = left.merge(right, on='id', how='inner')\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"

    assert cli_main(["baseline", str(good), "-o", str(baseline)]) == 0
    rc = cli_main(["check", str(bad), "--baseline", str(baseline)])
    out = capsys.readouterr()

    assert rc == 1, f"Expected violation exit code 1, got {rc}; stdout={out.out!r}, stderr={out.err!r}"
    assert "row_conservation" in out.out
    assert "unmatched" in out.out or "duplicated" in out.out


def test_merge_record_stores_counts_only_never_key_values(tmp_path):
    """Merge metadata stores integer unmatched/duplicated counts and no key values."""
    secret_key = "SECRET_CUSTOMER_KEY_987654"
    script = tmp_path / "secret_merge.py"
    script.write_text(
        "import pandas as pd\n"
        f"left = pd.DataFrame({{'id': ['{secret_key}', 'B', 'C'], 'x': [1, 2, 3]}})\n"
        f"right = pd.DataFrame({{'id': ['{secret_key}', '{secret_key}'], 'y': [10, 20]}})\n"
        "out = left.merge(right, on='id', how='inner')\n",
        encoding="utf-8",
    )
    records, error = capture_run(str(script))
    assert error is None, error
    merge_recs = [r for r in records if r.operation == "merge"]
    assert len(merge_recs) == 1
    meta = merge_recs[0].metadata
    assert meta.get("unmatched_rows") == 2
    assert meta.get("duplicated_rows") == 1
    serialized = json.dumps(merge_recs[0].to_dict(), default=str)
    assert secret_key not in serialized


def test_left_merge_unmatched_increase_fails_and_matching_passes(tmp_path):
    """A left merge with more unmatched rows fails even when output row count is unchanged."""
    good = tmp_path / "good_left.py"
    good.write_text(
        "import pandas as pd\n"
        "left = pd.DataFrame({'id': list(range(50)), 'v': list(range(50))})\n"
        "right = pd.DataFrame({'id': list(range(50)), 'w': list(range(50))})\n"
        "out = left.merge(right, on='id', how='left')\n",
        encoding="utf-8",
    )
    bad = tmp_path / "bad_left.py"
    bad.write_text(
        "import pandas as pd\n"
        "left = pd.DataFrame({'id': list(range(50)), 'v': list(range(50))})\n"
        "right = pd.DataFrame({'id': list(range(40)), 'w': list(range(40))})\n"
        "out = left.merge(right, on='id', how='left')\n",
        encoding="utf-8",
    )
    base_recs, err1 = capture_run(str(good))
    same_recs, err2 = capture_run(str(good))
    bad_recs, err3 = capture_run(str(bad))
    assert err1 is None and err2 is None and err3 is None

    assert evaluate(same_recs, base_recs, {}) == []
    violations = [v for v in evaluate(bad_recs, base_recs, {}) if v.check == "row_conservation"]
    assert violations, "Expected row_conservation violation when unmatched_rows increased"
    assert "unmatched" in violations[0].message
