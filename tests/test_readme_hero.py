"""The README Experimental Python block runs without a local data file."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_readme_hero_runs_in_a_clean_directory(tmp_path):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    experimental = readme.split("## Experimental", 1)
    assert len(experimental) == 2, "README needs an Experimental section"
    match = re.search(r"```python\n(.*?)```", experimental[1], re.S)
    assert match, "Experimental section has no Python block"
    assert "load_breast_cancer" in match.group(1)
    script = tmp_path / "hero.py"
    script.write_text(match.group(1), encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, str(script)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert (tmp_path / "trace.html").is_file()