<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/kishanraj41/autolineage/main/docs/brand/autolineage-lockup-dark.svg">
    <img src="https://raw.githubusercontent.com/kishanraj41/autolineage/main/docs/brand/autolineage-lockup.svg" alt="AutoLineage" width="380">
  </picture>
</h1>

<p align="center"><b>A zero-config regression test for data pipelines.</b><br>
Record a good run once. Compare later runs in CI. Fail on silent row loss, null spikes from type coercion, and metric shifts.</p>

<p align="center">
  <a href="https://pypi.org/project/autolineage/"><img src="https://img.shields.io/pypi/v/autolineage" alt="PyPI"></a>
  <a href="https://pypi.org/project/autolineage/"><img src="https://img.shields.io/pypi/pyversions/autolineage" alt="Python versions"></a>
  <a href="https://github.com/kishanraj41/autolineage/actions/workflows/ci.yml"><img src="https://github.com/kishanraj41/autolineage/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/kishanraj41/autolineage/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT"></a>
  <a href="https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6683825"><img src="https://img.shields.io/badge/paper-SSRN-blue.svg" alt="Paper"></a>
  <a href="https://colab.research.google.com/github/kishanraj41/autolineage/blob/main/examples/quickstart.ipynb"><img src="https://colab.research.google.com/assets/colab-badge.svg" alt="Open in Colab"></a>
</p>

AutoLineage is **research-stage** software for early users. It records pandas, scikit-learn, and PySpark operations in one process. Polars is not tracked yet.

Listed in [awesome-data-engineering](https://github.com/igorbarinov/awesome-data-engineering) and [awesome-mlops](https://github.com/kelvins/awesome-mlops).

## Quickstart

```bash
pip install autolineage
autolineage baseline pipeline.py -o baseline.json
autolineage check pipeline.py --baseline baseline.json
```

Exit code 0 means the checks passed. Exit code 1 means a check failed. Exit code 2 means the script failed, the baseline could not be read, or nothing was recorded.

### Example failing check

From the repository fixture `benchmarks/checks/cases/repro_003_*.py` (merge fan-out vs baseline):

```text
row_conservation repro_003_fault.py:5 merge rows 16 -> 20, baseline 16 -> 16; duplicated left rows 4, baseline 0 [SF-002, SF-018, SF-022]
1 violation(s)
```

Duplicate groups collapse with a count (`×N`). Use `--max-violations N` (default 20) to cap how many groups are printed.

### GitHub Actions

```yaml
name: lineage-check
on: [pull_request]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: pip install "autolineage[sklearn]"
      - run: autolineage check pipeline.py --baseline baseline.json
```

Commit a baseline from a known-good run (`autolineage baseline … -o baseline.json`) and keep it in the repository.

---

## What it checks

Five incident checks compare a run with a saved baseline and exit non-zero on a failure. Pages live under `docs/checks/`. A sixth rule fails when a recorded metric drops more than 5% against the baseline.

| Check | Catches |
|---|---|
| `row_conservation` | Unexpected row loss or growth at a step (including a truncated load) |
| `null_rate_after_coerce` | Null fraction rises after `to_datetime` / `to_numeric` / `astype` |
| `monotonic_cumulative` | Declared cumulative columns decrease |
| `unique_keys_timestamps` | Declared keys or time index are not unique |
| `freshness_and_volume` | Date goes backwards or a source leaves its volume band |
| `metric_change` | A recorded metric drops more than 5% vs the baseline |

## What it writes to disk

- **`baseline.json`** — records from a good run, plus any contract you passed. With redaction on (default), literal values in parameters are placeholders; column names, shapes, row counts, dtypes, and null rates stay. Set `AUTOLINEAGE_REDACT=0` to keep literals. Filter source-line text is stored only when `AUTOLINEAGE_SOURCE_TEXT=1`. File paths are stored relative to the script directory.
- **Temp files for child processes** — when a tracked script starts a child with `multiprocessing` / `multiprocess`, records travel as JSON under the system temp directory (`al-proc-*.json`) and are deleted after the parent joins the child. See [`SECURITY.md`](SECURITY.md).
- **Optional HTML / DOT / Mermaid** — only if you call visualization APIs (Experimental).

## Known limits

- **One machine.** A child started after tracking is on sends its records to the parent when joined. Cross-machine joining is up to you (OpenTelemetry lineage IDs help).
- **Threads.** Calls your code makes on its own threads are recorded. Library worker threads (for example forest trees with `n_jobs`) are not.
- **Monkey-patching is version-sensitive.** Tested against pandas 2.x / 3.x, scikit-learn 1.x, PySpark 3.x / 4.x.
- **Import order outside `__main__`.** Put `import autolineage.auto` first. Early imports in other modules are not rebound.
- **C-extension code is invisible.** Operations that never re-enter Python are not captured.
- **Python-only.**

---

## Experimental

Lineage graphs, the analyzer API, and notebook helpers are experimental. Prefer `autolineage baseline` / `autolineage check` for CI. `LineageAnalyzer` emits a one-time warning when constructed.

### Track a pipeline and open the graph

```python
import autolineage.auto        # that's the whole setup

import pandas as pd
from sklearn.datasets import load_breast_cancer
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import f1_score

df = load_breast_cancer(as_frame=True).frame.dropna()
df = df[df["mean radius"] < 25]
X = df.drop(columns=["target"])
y = df["target"]
X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, random_state=0)

model = RandomForestClassifier(n_estimators=100, random_state=0).fit(X_tr, y_tr)
preds = model.predict(X_te)
score = f1_score(y_te, preds)

from autolineage.auto import get_tracker
get_tracker().visualize("trace.html", open_browser=False)
```

The same script is [`examples/pipeline.py`](examples/pipeline.py). It uses the Wisconsin breast cancer dataset shipped with scikit-learn.

```bash
pip install "autolineage[sklearn]"
git clone https://github.com/kishanraj41/autolineage && cd autolineage
python examples/anomaly_demo.py
```

[Open the quickstart in Colab](https://colab.research.google.com/github/kishanraj41/autolineage/blob/main/examples/quickstart.ipynb).

### Analyzer and root cause

```python
from autolineage.core.analyzer import LineageAnalyzer
from autolineage.auto import get_tracker

analyzer = LineageAnalyzer(get_tracker())
analyzer.load_baseline("fingerprint.json")
for a in analyzer.detect_anomalies():
    print(f"[{a.severity}] {a.message}")
cause = analyzer.localize_root_cause("f1_score")
```

Fingerprints from `save_fingerprint` are separate from the CLI `baseline.json` format.

### OpenTelemetry (optional)

```python
from autolineage.otel import enable_otel_export

exporter = enable_otel_export()
# ... pipeline runs ...
exporter.shutdown()
```

Requires `pip install autolineage[otel]`. AutoLineage configures no exporter of its own.

---

## Installation

```bash
pip install autolineage
pip install "autolineage[sklearn]"   # recommended for most ML scripts
pip install "autolineage[otel]"
pip install "autolineage[all]"
```

The base install brings pandas. scikit-learn and PySpark are tracked when those packages are installed.

---

## What gets tracked

**pandas-io (10 hooks):** `read_csv`, `to_csv`, `read_parquet`, `to_parquet`, and the other readers and writers.

**pandas-transforms (60 hooks):** `dropna`, `fillna`, `merge`, `concat`, `get_dummies`, `to_datetime`, `to_numeric`, `Series.astype`, `groupby` aggregations, `drop_duplicates`, boolean filtering, `assign`, `sort_values`, `pivot_table`, `melt`, and the other frame methods in `autolineage/hooks/pandas_transform.py`.

**scikit-learn (235 hooks):** `train_test_split`, estimator `fit` / `predict` / `predict_proba` / `score`, preprocessor methods, `CountVectorizer` and `TfidfVectorizer`, metric functions, and construction of each hooked class.

**PySpark (49 hooks):** DataFrame transforms, `groupBy` aggregations, join variants, reader and writer methods, and actions. Counted with PySpark 4.3.0 installed.

See [`autolineage/hooks/`](autolineage/hooks/) for the full list.

---

## Architecture

Plugin-based. Each library is a single file implementing `BaseHookProvider`.

```
   User Code (unchanged)
           |
   Hook Providers (pandas | sklearn | pyspark | ...)
           |
   UnifiedTracker + TransformationRecord
           |
   Checks (CLI)     →  baseline / check
   LineageAnalyzer  →  anomalies, root causes (Experimental)
   Visualizer       →  HTML / DOT / Mermaid / Jupyter (Experimental)
```

---

## Real pipelines

The held-out study of third-party scripts is in [`benchmarks/real/`](benchmarks/real/). Its protocol was frozen before scoring. Two faults were scoreable. Coverage of pipeline-call lines on that re-score was 0.29.

---

## Documentation

- [Onboarding](docs/ONBOARDING.md)
- [Quickstart](docs/quickstart.md)
- [Security](SECURITY.md)
- [API reference](docs/api.md)
- [Changelog](CHANGELOG.md)

---

## Contributing

Add a new library in 5 steps:

1. Create `autolineage/hooks/your_lib_hooks.py`
2. Subclass `BaseHookProvider`
3. Implement `install(tracker)` and `uninstall()`
4. Register in `autolineage/hooks/registry.py`
5. Open a PR

See `autolineage/hooks/pandas_io.py` for the smallest working example (~110 LoC).

---

## Development

```bash
git clone https://github.com/kishanraj41/autolineage
cd autolineage
pip install -e ".[dev]"
pytest tests/
```

---

## License

MIT

---

## Citation

If you use AutoLineage in your research or work, please cite the SSRN preprint:

**Plain citation:**

> VG, K.R. (2026). *AutoLineage: Operation-Level Data Lineage for Python ML Pipelines via Import-Time Hooking*. SSRN preprint. https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6683825

**BibTeX:**

```bibtex
@misc{vg2026autolineage,
  title  = {AutoLineage: Operation-Level Data Lineage for Python ML Pipelines via Import-Time Hooking},
  author = {VG, Kishan Raj},
  year   = {2026},
  note   = {SSRN preprint, abstract\_id=6683825},
  url    = {https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6683825}
}
```
