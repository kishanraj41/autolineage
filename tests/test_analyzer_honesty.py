"""Analyzer honesty: aggregations are not data loss; unknown metrics refuse."""

from autolineage.core import TransformationRecord
from autolineage.core.analyzer import LineageAnalyzer, RunFingerprint
from autolineage.core.tracker import UnifiedTracker


def _tracker(*records):
    t = UnifiedTracker()
    for rec in records:
        t.record(rec if isinstance(rec, TransformationRecord) else TransformationRecord(**rec))
    return t


def test_groupby_and_drop_duplicates_are_not_row_loss_anomalies():
    t = _tracker(
        {"operation": "groupby.mean", "rows_before": 10000, "rows_after": 50},
        {"operation": "drop_duplicates", "rows_before": 5000, "rows_after": 100},
        {"operation": "pivot_table", "rows_before": 2000, "rows_after": 40},
        {"operation": "value_counts", "rows_before": 1000, "rows_after": 12},
        {"operation": "describe", "rows_before": 800, "rows_after": 8},
    )
    anomalies = LineageAnalyzer(t).detect_anomalies()
    row_ops = {a.operation for a in anomalies if a.metric in ("row_drop_percent", "row_delta")}
    assert row_ops == set()


def test_filter_still_flags_large_row_drop():
    t = _tracker({"operation": "filter", "rows_before": 10000, "rows_after": 100})
    anomalies = LineageAnalyzer(t).detect_anomalies()
    assert any(a.metric == "row_drop_percent" and a.operation == "filter" for a in anomalies)


def test_groupby_not_flagged_against_baseline_row_delta():
    t = _tracker({"operation": "groupby.sum", "rows_before": 1000, "rows_after": 10})
    bl = RunFingerprint(
        total_records=1,
        operation_sequence=["groupby.sum"],
        row_deltas={"groupby.sum:1": -50},
        rows_before={"groupby.sum:1": 1000},
    )
    anomalies = LineageAnalyzer(t).detect_anomalies(baseline=bl)
    assert not any(a.metric == "row_delta" for a in anomalies)


def test_localize_refuses_metric_never_recorded():
    t = _tracker(
        {"operation": "filter", "rows_before": 1000, "rows_after": 10},
        {
            "category": "evaluate",
            "operation": "accuracy_score",
            "metadata": {"metric_name": "accuracy_score", "metric_value": 0.5},
        },
    )
    bl = RunFingerprint(
        total_records=2,
        operation_sequence=["filter", "accuracy_score"],
        row_deltas={"filter:1": -10},
        metrics={"accuracy_score": 0.9},
    )
    cause = LineageAnalyzer(t).localize_root_cause("f1_score", baseline=bl)
    assert cause is not None
    assert "f1_score" in cause.explanation
    assert "was not recorded" in cause.explanation
    assert cause.evidence.get("refused") is True
    assert cause.root_operation == ""


def test_root_cause_includes_file_line_when_present():
    t = _tracker(
        {
            "operation": "filter",
            "rows_before": 10000,
            "rows_after": 50,
            "metadata": {"source_file": "pipe.py", "source_line": 17},
        },
        {
            "category": "evaluate",
            "operation": "f1_score",
            "metadata": {"metric_name": "f1_score", "metric_value": 0.0},
        },
    )
    cause = LineageAnalyzer(t).localize_root_cause()
    assert cause is not None
    assert cause.source_file == "pipe.py"
    assert cause.source_line == 17
    assert "pipe.py:17" in cause.explanation