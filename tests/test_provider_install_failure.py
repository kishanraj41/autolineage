"""Tests for issue #44: failed hook provider warnings and baseline provider checks."""

import json
import warnings
from unittest.mock import patch

import pytest

from autolineage.checks import load_run, save_run
from autolineage.cli import main as cli_main
from autolineage.core.tracker import UnifiedTracker
from autolineage.hooks import BaseHookProvider
from autolineage.hooks.registry import HookRegistry


class _BrokenProvider(BaseHookProvider):
    name = "broken-provider"
    required_package = "sys"

    def is_available(self) -> bool:
        return True

    def install(self, tracker) -> int:
        raise RuntimeError("boom during hook patch")

    def uninstall(self) -> None:
        pass


def test_install_all_warns_naming_provider_and_error(monkeypatch):
    """A provider that fails during install emits a warning with name and error."""
    monkeypatch.setattr(
        "autolineage.hooks.registry._PROVIDERS",
        [("fake.mod", "_BrokenProvider")],
    )
    monkeypatch.setattr(
        HookRegistry,
        "_load_provider",
        staticmethod(lambda mp, cn: _BrokenProvider()),
    )

    registry = HookRegistry()
    tracker = UnifiedTracker()
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            results = registry.install_all(tracker)
    finally:
        registry.uninstall_all()

    assert results == []
    messages = [str(w.message) for w in caught]
    assert any(
        "broken-provider" in m and "boom during hook patch" in m
        for m in messages
    ), f"Expected warning naming provider and error, got: {messages}"


def test_cli_check_fails_when_baseline_provider_missing(tmp_path, capsys):
    """`autolineage check` exits non-zero if a baseline provider is inactive now."""
    script = tmp_path / "pipe.py"
    script.write_text(
        "import pandas as pd\n"
        "df = pd.DataFrame({'a': [1, 2, 3, None]})\n"
        "df = df.dropna()\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"

    rc = cli_main(["baseline", str(script), "-o", str(baseline)])
    assert rc == 0

    payload = json.loads(baseline.read_text(encoding="utf-8"))
    assert "providers" in payload
    assert "pandas-transforms" in payload["providers"]

    # Simulate a provider active in the baseline (e.g. pandas-io) failing to install
    # during check, while pandas-transforms still records steps.
    def _fail_pandas_io(self, tracker):
        raise RuntimeError("simulated pandas-io failure")

    with patch(
        "autolineage.hooks.pandas_io.PandasIOHooks.install",
        _fail_pandas_io,
    ):
        rc_check = cli_main(["check", str(script), "--baseline", str(baseline)])

    captured = capsys.readouterr()
    assert rc_check != 0, (
        f"Expected non-zero exit when baseline provider is missing; "
        f"stdout={captured.out!r}, stderr={captured.err!r}"
    )
    assert "pandas-io" in captured.err


def test_cli_check_passes_for_legacy_baseline_without_providers(tmp_path):
    """Baselines written before v0.9.1 (no 'providers' key) still pass check."""
    script = tmp_path / "pipe.py"
    script.write_text(
        "import pandas as pd\n"
        "df = pd.DataFrame({'a': [1, 2, 3, None]})\n"
        "df = df.dropna()\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"

    rc = cli_main(["baseline", str(script), "-o", str(baseline)])
    assert rc == 0

    payload = json.loads(baseline.read_text(encoding="utf-8"))
    payload.pop("providers", None)
    baseline.write_text(json.dumps(payload), encoding="utf-8")

    rc_check = cli_main(["check", str(script), "--baseline", str(baseline)])
    assert rc_check == 0
