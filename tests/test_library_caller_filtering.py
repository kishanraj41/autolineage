"""Tests for issue #40: skipping calls whose direct caller is an installed library."""

import importlib
import sys

import pandas as pd
import pytest

from autolineage.core.tracker import UnifiedTracker
from autolineage.hooks.pandas_io import PandasIOHooks
from autolineage.hooks.pandas_transform import PandasTransformHooks


def _make_site_package(site_dir, pkg_name, body):
    pkg_dir = site_dir / pkg_name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init = pkg_dir / "__init__.py"
    init.write_text(body, encoding="utf-8")
    return init


@pytest.fixture
def fake_packages(tmp_path, monkeypatch):
    """Create two fake packages under a real `site-packages` directory."""
    site_dir = tmp_path / "site-packages"
    site_dir.mkdir()

    lib_body = (
        "import pandas as pd\n"
        "def run_ops(csv_path):\n"
        "    df = pd.read_csv(csv_path)\n"
        "    df = df.dropna()\n"
        "    df = df[df['a'] > 0]\n"
        "    other = pd.DataFrame({'a': [1, 2], 'b': [10, 20]})\n"
        "    df = df.merge(other, on='a')\n"
        "    _ = df.groupby('a').sum()\n"
        "    return df\n"
    )
    _make_site_package(site_dir, "fake_lifelines_pkg", lib_body)
    _make_site_package(site_dir, "team_pipeline_pkg", lib_body)

    monkeypatch.syspath_prepend(str(site_dir))
    for name in ("fake_lifelines_pkg", "team_pipeline_pkg"):
        sys.modules.pop(name, None)

    csv_path = tmp_path / "input.csv"
    pd.DataFrame({"a": [1, 2, None]}).to_csv(csv_path, index=False)

    yield (
        importlib.import_module("fake_lifelines_pkg"),
        importlib.import_module("team_pipeline_pkg"),
        csv_path,
    )

    for name in ("fake_lifelines_pkg", "team_pipeline_pkg"):
        sys.modules.pop(name, None)


def _install_pandas_hooks():
    tracker = UnifiedTracker()
    io_h = PandasIOHooks()
    tr_h = PandasTransformHooks()
    io_h.install(tracker)
    tr_h.install(tracker)
    return tracker, (io_h, tr_h)


def test_library_caller_skipped_by_default_while_user_calls_recorded(fake_packages, monkeypatch):
    """By default, calls from an installed library are skipped; user calls are recorded."""
    monkeypatch.delenv("AUTOLINEAGE_TRACK_LIBRARIES", raising=False)
    monkeypatch.delenv("AUTOLINEAGE_USER_PACKAGES", raising=False)
    fake_lib, _, csv_path = fake_packages

    tracker, hooks = _install_pandas_hooks()
    try:
        # Called inside site-packages/fake_lifelines_pkg -> must be skipped.
        fake_lib.run_ops(str(csv_path))
        assert tracker.records == [], (
            f"Expected 0 records from installed library, got {[r.operation for r in tracker.records]}"
        )

        # Direct user call -> must still be recorded.
        df = pd.read_csv(str(csv_path))
        df = df.dropna()
        ops = [r.operation for r in tracker.records]
        assert "read_csv" in ops
        assert "dropna" in ops
    finally:
        for h in reversed(hooks):
            h.uninstall()


def test_opt_in_records_library_internal_calls(fake_packages, monkeypatch):
    """Setting AUTOLINEAGE_TRACK_LIBRARIES=1 restores recording of library calls."""
    monkeypatch.setenv("AUTOLINEAGE_TRACK_LIBRARIES", "1")
    monkeypatch.delenv("AUTOLINEAGE_USER_PACKAGES", raising=False)
    fake_lib, _, csv_path = fake_packages

    tracker, hooks = _install_pandas_hooks()
    try:
        fake_lib.run_ops(str(csv_path))
        ops = [r.operation for r in tracker.records]
        assert "read_csv" in ops
        assert "dropna" in ops
        assert "merge" in ops
    finally:
        for h in reversed(hooks):
            h.uninstall()


def test_user_packages_treats_named_installed_package_as_user_code(fake_packages, monkeypatch):
    """AUTOLINEAGE_USER_PACKAGES tracks named pip-installed packages while skipping others."""
    monkeypatch.delenv("AUTOLINEAGE_TRACK_LIBRARIES", raising=False)
    monkeypatch.setenv("AUTOLINEAGE_USER_PACKAGES", "other_pkg, team-pipeline-pkg")
    fake_lib, team_pkg, csv_path = fake_packages

    tracker, hooks = _install_pandas_hooks()
    try:
        fake_lib.run_ops(str(csv_path))
        assert tracker.records == [], "Unlisted library should remain skipped"

        team_pkg.run_ops(str(csv_path))
        ops = [r.operation for r in tracker.records]
        assert "read_csv" in ops
        assert "dropna" in ops
        assert "merge" in ops
        # Source file should stamp the user-named package's file, not None.
        dropna_rec = next(r for r in tracker.records if r.operation == "dropna")
        assert dropna_rec.metadata.get("source_file", "").endswith("__init__.py")
        assert "team_pipeline_pkg" in dropna_rec.metadata.get("source_file", "")
    finally:
        for h in reversed(hooks):
            h.uninstall()
