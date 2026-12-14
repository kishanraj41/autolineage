"""LineageAnalyzer is experimental and warns once per process."""

import warnings

from autolineage.core.analyzer import ExperimentalWarning, LineageAnalyzer
from autolineage.core.tracker import UnifiedTracker


def test_lineage_analyzer_emits_experimental_warning_once(monkeypatch):
    monkeypatch.setattr(
        "autolineage.core.analyzer._EXPERIMENTAL_WARNED", False, raising=False,
    )
    import autolineage.core.analyzer as analyzer_mod
    analyzer_mod._EXPERIMENTAL_WARNED = False

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        LineageAnalyzer(UnifiedTracker())
        LineageAnalyzer(UnifiedTracker())
    experimental = [w for w in caught if issubclass(w.category, ExperimentalWarning)]
    assert len(experimental) == 1
    assert "experimental" in str(experimental[0].message).lower()