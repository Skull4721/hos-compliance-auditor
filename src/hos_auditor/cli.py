"""Command line: `python -m hos_auditor path/to/log.json` (or .csv)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from hos_auditor.engine import analyze
from hos_auditor.parsing import LogValidationError, parse_csv, parse_json
from hos_auditor.report import result_to_dict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hos-audit", description="Audit an ELD duty-status log (educational).")
    parser.add_argument("path", type=Path, help="JSON or CSV log file")
    parser.add_argument("--tz", help="home-terminal time zone (CSV default America/Chicago)")
    parser.add_argument("--cycle", choices=["70/8", "60/7"], help="override the cycle")
    parser.add_argument("--short-haul", action="store_true", help="flag the log as 150 air-mile short haul")
    parser.add_argument("--json", action="store_true", help="print the full result as JSON")
    args = parser.parse_args(argv)

    text = args.path.read_bytes()
    options = {"home_terminal_tz": args.tz, "cycle": args.cycle, "short_haul": True if args.short_haul else None}
    try:
        if args.path.suffix.lower() == ".csv":
            log = parse_csv(text, **{k: v for k, v in options.items() if v is not None})
        else:
            log = parse_json(text, **options)
    except LogValidationError as exc:
        print("The log could not be analyzed:", file=sys.stderr)
        for issue in exc.issues:
            print(f"  - {issue}", file=sys.stderr)
        return 2

    result = analyze(log)
    data = result_to_dict(result)
    if args.json:
        print(json.dumps(data, indent=2))
        return 1 if not result.compliant else 0

    print(f"Violations: {len(result.violations)}")
    for v in data["violations"]:
        flag = " (provisional)" if v["provisional"] else ""
        print(f"  [{v['severity']}] {v['title']} ({v['citation']}) at {v['start']}: +{v['over']}{flag}")
        print(f"      {v['explanation']}")
    a = data["available"]
    print("Available now:")
    print(f"  can drive {a['can_drive_for']} (limited by {a['limiting_factor']})")
    print(f"  11-hour clock {a['drive_left']} | 14-hour window {a['window_left']}")
    print(f"  cycle {a['cycle_left']} | break required in {a['break_due_in']}")
    return 1 if not result.compliant else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
