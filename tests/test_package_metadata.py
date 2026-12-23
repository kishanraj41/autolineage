"""Tests for package metadata and version consistency (Task 5 / 0.9.1 prep)."""

from pathlib import Path
import re

import autolineage

ROOT = Path(__file__).resolve().parents[1]


def _read_pyproject_project() -> dict:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    try:
        import tomllib
        return tomllib.loads(text)["project"]
    except ModuleNotFoundError:
        project = {}
        for key in ("version", "description"):
            match = re.search(rf'^{key}\s*=\s*"([^"]+)"', text, re.MULTILINE)
            assert match, f"Missing {key} in pyproject.toml"
            project[key] = match.group(1)
        return project


def test_pyproject_description_and_version_091():
    project = _read_pyproject_project()
    assert project["version"] == "0.9.1"
    assert autolineage.__version__ == project["version"]

    desc = project["description"].lower()
    assert "baseline" in desc and "check" in desc
    assert desc.index("baseline") < 40, (
        f"Description should lead with baseline/check: {project['description']!r}"
    )
    assert "root-cause" not in desc and "root cause" not in desc
