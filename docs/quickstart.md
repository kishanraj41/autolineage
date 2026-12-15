# Quickstart

AutoLineage is a zero-config regression test for data pipelines: record a good run, compare later runs, fail CI on silent damage.

- README: https://github.com/kishanraj41/autolineage#readme
- Onboarding: [docs/ONBOARDING.md](ONBOARDING.md)
- Security: [SECURITY.md](../SECURITY.md)
- API reference: [docs/api.md](api.md)
- Colab notebook: https://colab.research.google.com/github/kishanraj41/autolineage/blob/main/examples/quickstart.ipynb

## Install

```bash
pip install "autolineage[sklearn]"     # pandas + scikit-learn hooks
pip install "autolineage[all]"         # adds PySpark hooks and Jupyter extras
```

## CLI: baseline and check

```bash
autolineage baseline pipeline.py -o baseline.json
autolineage check pipeline.py --baseline baseline.json
```

Exit code 0 means the checks passed. Exit code 1 means a check failed. Exit code 2 means the script failed, the baseline could not be read, or nothing was recorded.

Pass script arguments after `--`:

```bash
autolineage check pipeline.py --baseline baseline.json -- --input data.csv
```

Cap printed groups with `--max-violations N` (default 20).

## One import (optional tracking API)

```python
import autolineage.auto                # must come before you import tracked symbols

import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import f1_score
# ... your pipeline, unchanged ...

from autolineage.auto import get_tracker
tracker = get_tracker()
print(tracker)                         # summary of recorded operations
tracker.visualize("trace.html")        # interactive graph (Experimental)
```

`import autolineage.auto` patches pandas, scikit-learn and PySpark at import time. A symbol your script imports *before* that line is rebound in `__main__` automatically, with a warning; a symbol imported early inside another module is not. Putting `import autolineage.auto` first avoids both.

## Experimental analyzer

```python
from autolineage.core.analyzer import LineageAnalyzer
from autolineage.auto import get_tracker

analyzer = LineageAnalyzer(get_tracker())
analyzer.save_fingerprint("fingerprint.json")
analyzer.load_baseline("fingerprint.json")
for a in analyzer.detect_anomalies():
    print(a.severity, a.message)
```

Prefer the CLI baseline/check format for CI. Analyzer fingerprints are a separate file format.

## Runnable examples

- `examples/pipeline.py`: breast-cancer script; writes `trace.html`.
- `examples/anomaly_demo.py`: clean run, then a planted filter bug.
- `examples/quickstart.ipynb`: the Colab notebook.

## History note

Earlier versions (0.1 to 0.3) shipped a `lineage` command-line tool, a SQLite-backed `DatasetTracker` and an EU AI Act compliance reporter. Those were removed in v0.4.1. The current CLI is `autolineage baseline` / `autolineage check` only.
