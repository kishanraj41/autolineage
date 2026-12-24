"""Command line for the incident checks.

``autolineage baseline script.py -o baseline.json`` records a good run.
``autolineage check script.py --baseline baseline.json`` exits non-zero
when a check fails, so a CI job can run it. Arguments after ``--`` are
passed to the script.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import List, Sequence, Tuple

from .checks import (
    Violation,
    capture_run_details,
    evaluate,
    load_contract,
    load_run,
    load_run_providers,
    missing_providers,
    save_run,
)
from .hooks.registry import HookRegistry

EXIT_VIOLATION = 1
EXIT_ERROR = 2


def format_violations(violations: Sequence[Violation], *, max_groups: int = 20
                      ) -> Tuple[str, bool]:
    """Group violations for printing; return body text and whether output was cut."""
    buckets: dict[tuple, list[Violation]] = defaultdict(list)
    for item in violations:
        key = (item.check, item.source_file, item.source_line, item.operation)
        buckets[key].append(item)

    grouped: List[Tuple[int, int, Violation]] = []
    for items in buckets.values():
        order = min(v.order for v in items)
        grouped.append((order, len(items), items[0]))
    grouped.sort(key=lambda row: row[0] if row[0] >= 0 else sys.maxsize)

    total_groups = len(grouped)
    total_count = len(violations)
    truncated = total_groups > max_groups
    shown = grouped[:max_groups]

    lines: List[str] = []
    for _, count, rep in shown:
        line = rep.format()
        if count > 1:
            line += f" ×{count}"
        lines.append(line)

    if truncated and grouped:
        earliest = grouped[0][2]
        place = _violation_place(earliest)
        lines.append(
            f"showing {len(shown)} of {total_groups} groups "
            f"({total_count} violations); earliest: {place}"
        )
    return "\n".join(lines), truncated


def _violation_place(violation: Violation) -> str:
    if violation.source_file and violation.source_line:
        return f"{violation.source_file}:{violation.source_line}"
    return violation.operation


def main(argv=None) -> int:
    """Run a baseline capture or a check. Returns the process exit code."""
    argv = list(sys.argv[1:] if argv is None else argv)
    script_args = []
    if "--" in argv:
        split = argv.index("--")
        argv, script_args = argv[:split], argv[split + 1:]

    parser = argparse.ArgumentParser(
        prog="autolineage",
        epilog="Arguments after -- are passed to the script.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    baseline = sub.add_parser("baseline", help="record a run to compare against")
    baseline.add_argument("script")
    baseline.add_argument("-o", "--output", required=True)
    baseline.add_argument("--contract", help="JSON file of declared columns")

    check = sub.add_parser("check", help="compare a run with a saved baseline")
    check.add_argument("script")
    check.add_argument("--baseline", required=True)
    check.add_argument("--contract", help="JSON file of declared columns")
    check.add_argument(
        "--max-violations",
        type=int,
        default=20,
        metavar="N",
        help="maximum number of violation groups to print (default: 20)",
    )

    hooks_cmd = sub.add_parser(
        "hooks",
        help="list hooks that would be installed, without patching anything",
    )
    hooks_cmd.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="emit hook inventory as JSON",
    )

    args = parser.parse_args(argv)
    if args.command == "hooks":
        entries = HookRegistry().list_hooks()
        total = sum(entry["count"] for entry in entries)
        errors = [
            {"provider": entry["provider"], "error": entry["error"]}
            for entry in entries
            if entry.get("error")
        ]
        if args.as_json:
            payload = {"total": total, "providers": entries}
            if errors:
                payload["errors"] = errors
            print(json.dumps(payload, indent=2))
            return EXIT_ERROR if errors else 0
        for entry in entries:
            if entry.get("error"):
                print(f"{entry['provider']} (error): {entry['error']}")
                continue
            print(f"{entry['provider']} ({entry['count']}):")
            for target in entry["targets"]:
                print(f"  {target}")
        print(f"total: {total} hooks across {len(entries)} provider(s)")
        if errors:
            print(
                f"error: {len(errors)} hook provider(s) failed to list targets",
                file=sys.stderr,
            )
            return EXIT_ERROR
        return 0

    contract = load_contract(args.contract) if args.contract else None
    if args.command == "baseline":
        records, error, active_providers = capture_run_details(
            args.script, contract, script_args
        )
        if error:
            print(error, file=sys.stderr)
            return EXIT_ERROR
        if not records:
            return _nothing_recorded(args.script)
        save_run(args.output, records, contract,
                 root=str(Path(args.script).resolve().parent),
                 providers=active_providers)
        print(f"wrote {args.output} ({len(records)} records)")
        return 0

    try:
        baseline_records, saved_contract = load_run(args.baseline)
        baseline_providers = load_run_providers(args.baseline)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"could not read baseline: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if not baseline_records:
        print(f"baseline {args.baseline} holds no records; record it again",
              file=sys.stderr)
        return EXIT_ERROR
    if contract is None:
        contract = saved_contract
    records, error, active_providers = capture_run_details(
        args.script, contract, script_args
    )
    if error:
        print(error, file=sys.stderr)
        return EXIT_ERROR
    missing = missing_providers(active_providers, baseline_providers)
    if missing:
        print(
            "hook provider(s) active in baseline are not active in this run: "
            + ", ".join(missing),
            file=sys.stderr,
        )
        return EXIT_ERROR
    if not records:
        return _nothing_recorded(args.script)
    violations = evaluate(records, baseline_records, contract)
    if violations:
        body, _ = format_violations(violations, max_groups=args.max_violations)
        print(body)
        print(f"{len(violations)} violation(s)")
        return EXIT_VIOLATION
    print(f"no violations ({len(records)} records)")
    return 0


def _nothing_recorded(script: str) -> int:
    """A run with no records cannot pass: there is nothing to compare."""
    print(
        f"{script} ran and no pandas or scikit-learn call was recorded, "
        "so there is nothing to check",
        file=sys.stderr,
    )
    return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())