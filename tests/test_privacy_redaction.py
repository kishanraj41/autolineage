"""Baseline JSON and checks must not leak literal data values by default."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from autolineage.checks import capture_run, evaluate, save_run

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "benchmarks" / "checks" / "cases"


def _pipeline_script() -> str:
    return """
import autolineage.auto  # noqa: F401
import pandas as pd

df = pd.DataFrame({"city": ["Austin", "Dallas", "Houston"], "a": [1, 2, None]})
df = df[df.city.isin(["Austin", "Dallas"])]
df = df.fillna("SECRET-VALUE")
df = df.replace({"a": "PRIVATE"})
"""


def _capture_to_baseline(
    tmp_path: Path, monkeypatch, *, redact: Optional[str], source_text: Optional[str] = None,
) -> str:
    if redact is None:
        monkeypatch.delenv("AUTOLINEAGE_REDACT", raising=False)
    else:
        monkeypatch.setenv("AUTOLINEAGE_REDACT", redact)
    if source_text is None:
        monkeypatch.delenv("AUTOLINEAGE_SOURCE_TEXT", raising=False)
    else:
        monkeypatch.setenv("AUTOLINEAGE_SOURCE_TEXT", source_text)
    monkeypatch.setenv("AUTOLINEAGE_QUIET", "1")
    script = tmp_path / "pipeline.py"
    script.write_text(_pipeline_script(), encoding="utf-8")
    out = tmp_path / "baseline.json"
    records, error = capture_run(str(script))
    assert error is None, error
    assert records
    save_run(str(out), records, root=str(tmp_path))
    return out.read_text(encoding="utf-8")


def test_baseline_redacts_literals_by_default(tmp_path, monkeypatch):
    body = _capture_to_baseline(tmp_path, monkeypatch, redact=None)
    for secret in ("Austin", "Dallas", "SECRET-VALUE", "PRIVATE"):
        assert secret not in body


def test_baseline_retains_literals_when_redact_off(tmp_path, monkeypatch):
    body = _capture_to_baseline(tmp_path, monkeypatch, redact="0", source_text="1")
    assert "Austin" in body
    assert "Dallas" in body
    assert "SECRET-VALUE" in body
    assert "PRIVATE" in body


def test_check_finds_row_drop_and_null_spike_with_redaction_on(monkeypatch):
    monkeypatch.setenv("AUTOLINEAGE_REDACT", "1")
    monkeypatch.setenv("AUTOLINEAGE_QUIET", "1")
    baseline, base_err = capture_run(str(CASES / "repro_003_baseline.py"))
    current, cur_err = capture_run(str(CASES / "repro_003_fault.py"))
    assert base_err is None and cur_err is None
    row_hits = [v for v in evaluate(current, baseline, {}) if v.check == "row_conservation"]
    assert row_hits

    baseline2, _ = capture_run(str(CASES / "repro_001_baseline.py"))
    current2, _ = capture_run(str(CASES / "repro_001_fault.py"))
    null_hits = [v for v in evaluate(current2, baseline2, {}) if v.check == "null_rate_after_coerce"]
    assert null_hits


def test_filter_source_line_not_in_baseline_without_source_text(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTOLINEAGE_SOURCE_TEXT", raising=False)
    monkeypatch.delenv("AUTOLINEAGE_REDACT", raising=False)
    monkeypatch.setenv("AUTOLINEAGE_QUIET", "1")
    script = tmp_path / "filter.py"
    script.write_text(
        """
import autolineage.auto
import pandas as pd
df = pd.DataFrame({"city": ["Austin"] * 5})
df = df[df["city"] == "Austin"]
""",
        encoding="utf-8",
    )
    records, error = capture_run(str(script))
    assert error is None
    for rec in records:
        assert "Austin" not in json.dumps(rec.parameters, default=str)


def test_filter_source_line_stored_when_source_text_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOLINEAGE_SOURCE_TEXT", "1")
    monkeypatch.setenv("AUTOLINEAGE_REDACT", "0")
    monkeypatch.setenv("AUTOLINEAGE_QUIET", "1")
    script = tmp_path / "filter.py"
    script.write_text(
        """
import autolineage.auto
import pandas as pd
df = pd.DataFrame({"city": ["Austin"] * 5})
df = df[df["city"] == "Austin"]
""",
        encoding="utf-8",
    )
    records, error = capture_run(str(script))
    assert error is None
    blob = json.dumps([r.parameters for r in records], default=str)
    assert "Austin" in blob or "city" in blob