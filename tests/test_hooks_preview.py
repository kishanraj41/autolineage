"""Tests for issue #39: `autolineage hooks` previews targets without patching."""

import json

import pandas as pd

from autolineage.cli import main as cli_main
from autolineage.core.tracker import UnifiedTracker
from autolineage.hooks import BaseHookProvider
from autolineage.hooks.pandas_io import PandasIOHooks
from autolineage.hooks.pandas_transform import PandasTransformHooks
from autolineage.hooks.pyspark_hooks import PySparkHooks
from autolineage.hooks.registry import HookRegistry
from autolineage.hooks.sklearn_hooks import SklearnHooks


def _snapshot_pandas_callables():
    return {
        "pd.read_csv": pd.read_csv,
        "pd.merge": pd.merge,
        "pd.concat": pd.concat,
        "pd.to_datetime": pd.to_datetime,
        "DataFrame.dropna": pd.DataFrame.dropna,
        "DataFrame.merge": pd.DataFrame.merge,
        "DataFrame.__getitem__": pd.DataFrame.__getitem__,
        "DataFrame.__setitem__": pd.DataFrame.__setitem__,
        "Series.map": pd.Series.map,
        "Series.astype": pd.Series.astype,
    }


class _FailingListProvider(BaseHookProvider):
    name = "broken-preview"
    required_package = "sys"

    def is_available(self) -> bool:
        return True

    def list_targets(self):
        raise RuntimeError("boom listing targets")

    def install(self, tracker) -> int:
        return 0

    def uninstall(self) -> None:
        pass


def test_cli_hooks_text_and_json_without_patching(capsys):
    """`autolineage hooks` and `--json` list provider, target, count and patch nothing."""
    before = _snapshot_pandas_callables()
    before_global = set(HookRegistry._globally_installed)

    rc_text = cli_main(["hooks"])
    assert rc_text == 0
    text_out = capsys.readouterr().out
    assert "pandas-io" in text_out
    assert "pandas-transforms" in text_out
    assert "pandas.read_csv" in text_out
    assert "pandas.DataFrame.dropna" in text_out
    assert "total:" in text_out

    rc_json = cli_main(["hooks", "--json"])
    assert rc_json == 0
    data = json.loads(capsys.readouterr().out)
    assert isinstance(data["total"], int) and data["total"] > 0
    by_provider = {p["provider"]: p for p in data["providers"]}
    assert "pandas-io" in by_provider
    assert "pandas-transforms" in by_provider
    assert by_provider["pandas-io"]["count"] == len(by_provider["pandas-io"]["targets"]) == 10
    assert by_provider["pandas-transforms"]["count"] == len(by_provider["pandas-transforms"]["targets"]) == 60
    assert "pandas.read_csv" in by_provider["pandas-io"]["targets"]
    assert "pandas.DataFrame.merge" in by_provider["pandas-transforms"]["targets"]

    # Prove nothing was patched.
    after = _snapshot_pandas_callables()
    for name, orig_fn in before.items():
        assert after[name] is orig_fn, f"{name} was patched by `autolineage hooks`"
        assert not hasattr(after[name], "__wrapped__"), f"{name} appears wrapped"
    assert HookRegistry._globally_installed == before_global


def test_cli_hooks_reports_provider_error_in_text_and_json_and_exits_nonzero(monkeypatch, capsys):
    """A provider whose list_targets() fails is reported in text and --json and exits non-zero."""
    monkeypatch.setattr(
        "autolineage.hooks.registry._PROVIDERS",
        [("fake.mod", "_FailingListProvider")],
    )
    monkeypatch.setattr(
        HookRegistry,
        "_load_provider",
        staticmethod(lambda mp, cn: _FailingListProvider()),
    )

    rc_text = cli_main(["hooks"])
    captured_text = capsys.readouterr()
    combined_text = captured_text.out + captured_text.err
    assert rc_text != 0, f"Expected non-zero exit for text mode, got {rc_text}"
    assert "broken-preview" in combined_text
    assert "boom listing targets" in combined_text

    rc_json = cli_main(["hooks", "--json"])
    captured_json = capsys.readouterr()
    assert rc_json != 0, f"Expected non-zero exit for --json mode, got {rc_json}"
    data = json.loads(captured_json.out)
    assert len(data["providers"]) == 1
    entry = data["providers"][0]
    assert entry["provider"] == "broken-preview"
    assert "boom listing targets" in (entry.get("error") or "")
    assert any(
        err.get("provider") == "broken-preview" and "boom listing targets" in err.get("error", "")
        for err in data.get("errors", [])
    )


def test_list_targets_counts_match_install_counts():
    """Dry-run target counts match actual install counts across available providers."""
    providers = [PandasIOHooks(), PandasTransformHooks()]
    sklearn_provider = SklearnHooks()
    if sklearn_provider.is_available():
        providers.append(sklearn_provider)
    pyspark_provider = PySparkHooks()
    if pyspark_provider.is_available():
        providers.append(pyspark_provider)

    for provider in providers:
        targets = provider.list_targets()
        tracker = UnifiedTracker()
        try:
            installed_count = provider.install(tracker)
        finally:
            provider.uninstall()
        assert len(targets) == installed_count, (
            f"{provider.name}: list_targets()={len(targets)} != install()={installed_count}"
        )
        assert len(set(targets)) == len(targets)
