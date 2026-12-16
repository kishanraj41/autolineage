# Security

## Network and telemetry

AutoLineage makes **no network calls** and sends **no telemetry**. Tracking, checks, and visualization run in-process on the machine that imports the package or runs the CLI.

## Baseline JSON

`autolineage baseline` writes a JSON file (typically committed for CI) containing:

- the optional **contract** you passed
- a list of **records** (operation name, library, shapes, row counts, column names, parameters, metadata such as source file/line and null rates)

With **`AUTOLINEAGE_REDACT` on** (the default):

- literal values in parameters become placeholders such as `<redacted str len=6>` or `<redacted list len=2>`
- column names, axis/how, dtypes, shapes, row counts, and null rates remain

With **`AUTOLINEAGE_REDACT=0`**:

- parameters keep JSON-serialisable literals (filter values, `fillna` values, replace/map mappings, and so on), matching pre-0.9 behaviour

Filter **source-line text** is stored only when **`AUTOLINEAGE_SOURCE_TEXT=1`**. Path and line number are still recorded when source stamping is on (`AUTOLINEAGE_SOURCE_STAMP`, default on) so `check` can print `file:line`.

Paths in the baseline are stored relative to the script directory when possible.

## Child-process temp files

When a tracked script starts a child process with `multiprocessing` or `multiprocess` after tracking is on, the child writes its records as JSON to a temporary file under the system temp directory (prefix `al-proc-`, suffix `.json`), with restrictive permissions where the OS allows (`0o600`). The parent reads that file when the child is joined and then deletes it. Files that outlive a crash may remain until the OS clears the temp directory; do not put secrets into process payloads beyond what the recorded operations already capture.

## Reporting a vulnerability

Email **kishanraj41@gmail.com** with a description of the issue and steps to reproduce. Do not open a public GitHub issue for an unfixed vulnerability.
