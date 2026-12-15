"""Child-process handoff files are JSON, not pickle."""

import json
import os
from pathlib import Path

from autolineage.core import TransformationRecord
from autolineage.core.tracker import UnifiedTracker
from autolineage.hooks import process_hooks


def test_write_records_payload_is_valid_json(tmp_path):
    path = str(tmp_path / "al-proc-test.json")
    rec = TransformationRecord(
        operation="dropna",
        library="pandas-transforms",
        rows_before=3,
        rows_after=2,
        input_shape=(3, 1),
        output_shape=(2, 1),
        metadata={"source_file": "pipe.py", "source_line": 4},
    )
    process_hooks._write_records(path, [rec])
    raw = Path(path).read_bytes()
    assert not raw.startswith(b"\x80")  # pickle protocol marker
    payload = json.loads(raw.decode("utf-8"))
    assert isinstance(payload, list)
    assert payload[0]["operation"] == "dropna"
    assert payload[0]["rows_before"] == 3
    assert "pickle" not in raw.decode("utf-8").lower()


def test_collect_reads_json_into_tracker(tmp_path, monkeypatch):
    path = str(tmp_path / "al-proc-in.json")
    rec = TransformationRecord(operation="filter", rows_before=10, rows_after=4)
    process_hooks._write_records(path, [rec])
    tracker = UnifiedTracker()
    monkeypatch.setattr(process_hooks, "_TRACKER", tracker)
    with process_hooks._LOCK:
        process_hooks._PENDING[path] = os.getpid()
    process_hooks._collect(path)
    assert [r.operation for r in tracker.records] == ["filter"]
    assert not Path(path).exists()