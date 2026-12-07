"""Parse and validate duty-status logs from JSON or CSV.

The engine assumes a clean log: every minute between the first and last
record belongs to exactly one duty status. This module enforces that
(contiguity, no overlaps, no gaps) and turns timestamps into timezone-aware
datetimes. Problems that make analysis impossible raise LogValidationError
with every issue found, so a user can fix them all in one pass.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from hos_auditor.models import DutyLog, DutyStatus, Event
from hos_auditor.rules import CYCLES

MAX_EVENTS = 5000
MAX_SPAN = timedelta(days=31)

_STATUS_ALIASES: dict[str, DutyStatus] = {
    "OFF": DutyStatus.OFF,
    "OFF_DUTY": DutyStatus.OFF,
    "OFFDUTY": DutyStatus.OFF,
    "1": DutyStatus.OFF,
    "SB": DutyStatus.SB,
    "SLEEPER": DutyStatus.SB,
    "SLEEPER_BERTH": DutyStatus.SB,
    "2": DutyStatus.SB,
    "D": DutyStatus.D,
    "DR": DutyStatus.D,
    "DRIVING": DutyStatus.D,
    "3": DutyStatus.D,
    "ON": DutyStatus.ON,
    "ON_DUTY": DutyStatus.ON,
    "ONDUTY": DutyStatus.ON,
    "ON_DUTY_NOT_DRIVING": DutyStatus.ON,
    "4": DutyStatus.ON,
}

_TRUE = {"1", "true", "yes", "y", "t"}
_FALSE = {"", "0", "false", "no", "n", "f"}


class LogValidationError(ValueError):
    """Raised when a log cannot be analyzed. `issues` lists every problem."""

    def __init__(self, issues: list[str]):
        self.issues = issues
        super().__init__("; ".join(issues))


def parse_status(raw: Any) -> DutyStatus:
    key = str(raw).strip().upper().replace(" ", "_").replace("-", "_")
    if key not in _STATUS_ALIASES:
        raise ValueError(f"unknown duty status {raw!r} (use OFF, SB, D or ON)")
    return _STATUS_ALIASES[key]


def parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return False
    text = str(raw).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"expected true/false, got {raw!r}")


def load_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise LogValidationError([f"unknown time zone {name!r} (use an IANA name such as America/Chicago)"]) from exc


def parse_timestamp(raw: Any, tz: ZoneInfo, warnings: list[str]) -> datetime:
    """Parse ISO 8601. Naive times are read as home-terminal local time."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"missing or invalid timestamp {raw!r}")
    text = raw.strip()
    try:
        value = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"cannot read timestamp {text!r}; use ISO 8601 like 2026-03-02T06:00-07:00") from exc
    if value.tzinfo is None:
        local = value.replace(tzinfo=tz)
        # A wall-clock time inside the spring-forward gap does not exist.
        round_trip = local.astimezone(UTC).astimezone(tz)
        if round_trip.replace(tzinfo=None) != value:
            raise ValueError(f"{text} does not exist in {tz.key} (daylight saving time gap); add a UTC offset")
        if local.utcoffset() != local.replace(fold=1).utcoffset():
            warnings.append(f"{text} is ambiguous in {tz.key} (clocks fall back); read as the first occurrence")
    else:
        local = value
    if local.second or local.microsecond:
        warnings.append(f"{text} has seconds; the engine works in whole minutes so it was truncated")
        local = local.replace(second=0, microsecond=0)
    return local.astimezone(UTC)


def build_log(
    records: Iterable[Mapping[str, Any]],
    *,
    home_terminal_tz: str,
    cycle: str = "70/8",
    short_haul: Any = False,
    day_start_hour: Any = 0,
    driver: str = "",
    as_of: str | None = None,
) -> DutyLog:
    """Validate raw records and build a DutyLog. Raises LogValidationError."""
    tz = load_zone(home_terminal_tz)
    issues: list[str] = []
    warnings: list[str] = []

    if cycle not in CYCLES:
        issues.append(f"cycle must be one of {', '.join(CYCLES)}, got {cycle!r}")
    try:
        start_hour = int(day_start_hour)
        if not 0 <= start_hour <= 23:
            raise ValueError
    except (TypeError, ValueError):
        issues.append("day_start_hour must be a whole number from 0 to 23")
        start_hour = 0
    try:
        short = parse_bool(short_haul)
    except ValueError as exc:
        issues.append(f"short_haul: {exc}")
        short = False

    rows = list(records)
    if not rows:
        issues.append("the log has no duty-status records")
    if len(rows) > MAX_EVENTS:
        issues.append(f"the log has {len(rows)} records; the limit is {MAX_EVENTS}")
        rows = []

    parsed: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        where = f"record {index}"
        try:
            status = parse_status(row.get("status"))
            start = parse_timestamp(row.get("start"), tz, warnings)
            end_raw = row.get("end")
            end = parse_timestamp(end_raw, tz, warnings) if end_raw not in (None, "") else None
            adverse = parse_bool(row.get("adverse", False))
        except ValueError as exc:
            issues.append(f"{where}: {exc}")
            continue
        if adverse and status is not DutyStatus.D:
            warnings.append(f"{where}: adverse flag only matters on driving records; it was kept anyway")
        parsed.append(
            {
                "where": where,
                "status": status,
                "start": start,
                "end": end,
                "note": str(row.get("note") or "").strip()[:200],
                "adverse": adverse,
            }
        )

    as_of_dt: datetime | None = None
    if as_of:
        try:
            as_of_dt = parse_timestamp(as_of, tz, warnings)
        except ValueError as exc:
            issues.append(f"as_of: {exc}")

    # Fill open ends from the next record's start, then the as_of time.
    for i, rec in enumerate(parsed):
        if rec["end"] is None:
            if i + 1 < len(parsed):
                rec["end"] = parsed[i + 1]["start"]
            elif as_of_dt is not None:
                rec["end"] = as_of_dt
            else:
                issues.append(f"{rec['where']}: the last record needs an end time (or give as_of)")

    events: list[Event] = []
    previous: dict[str, Any] | None = None
    for rec in parsed:
        if rec["end"] is None:
            continue
        if rec["end"] <= rec["start"]:
            issues.append(f"{rec['where']}: end must be after start")
            continue
        if previous is not None:
            if rec["start"] < previous["start"]:
                issues.append(f"{rec['where']}: records are not in time order")
            elif rec["start"] < previous["end"]:
                issues.append(
                    f"{rec['where']}: overlaps {previous['where']} by {_fmt_gap(previous['end'] - rec['start'])}"
                )
            elif rec["start"] > previous["end"]:
                issues.append(
                    f"{rec['where']}: gap of {_fmt_gap(rec['start'] - previous['end'])} after "
                    f"{previous['where']}; every minute must have a duty status"
                )
        events.append(Event(rec["status"], rec["start"], rec["end"], rec["note"], rec["adverse"]))
        previous = rec

    if as_of_dt is not None and events and as_of_dt < events[-1].end:
        issues.append("as_of is before the end of the last record")
    if events and events[-1].end - events[0].start > MAX_SPAN:
        issues.append("the log covers more than 31 days; split it into smaller files")

    if issues:
        raise LogValidationError(issues)

    if events[0].status.is_rest:
        warnings.append(
            "the log starts off duty; hours before the first record are unknown, so the driver is "
            "assumed fully rested and the cycle starts at zero"
        )
    else:
        warnings.append(
            "the log starts on duty; the driver is assumed to have had 10 hours off just before it, "
            "and on-duty hours before the log are treated as zero"
        )

    return DutyLog(
        events=tuple(events),
        home_terminal_tz=tz.key,
        cycle=cycle,
        short_haul=short,
        day_start_hour=start_hour,
        driver=str(driver or "")[:80],
        warnings=tuple(dict.fromkeys(warnings)),
    )


def _fmt_gap(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    return f"{minutes // 60}h {minutes % 60:02d}m"


def parse_json(text: str | bytes, **overrides: Any) -> DutyLog:
    """Parse the JSON log format (see README). Keyword overrides win over the file."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LogValidationError([f"invalid JSON: {exc.msg} at line {exc.lineno}"]) from exc
    if isinstance(data, list):
        data = {"events": data}
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise LogValidationError(['JSON must be an object with an "events" list'])
    options: dict[str, Any] = {
        "home_terminal_tz": data.get("home_terminal_tz", "America/Chicago"),
        "cycle": data.get("cycle", "70/8"),
        "short_haul": data.get("short_haul", False),
        "day_start_hour": data.get("day_start_hour", 0),
        "driver": data.get("driver", ""),
        "as_of": data.get("as_of"),
    }
    options.update({k: v for k, v in overrides.items() if v is not None})
    records = [r if isinstance(r, dict) else {} for r in data["events"]]
    return build_log(records, **options)


def parse_csv(text: str | bytes, **options: Any) -> DutyLog:
    """Parse CSV with a header row: status,start[,end][,note][,adverse]."""
    if isinstance(text, bytes):
        text = text.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames or not {"status", "start"} <= {f.strip().lower() for f in reader.fieldnames}:
        raise LogValidationError(["CSV needs a header row with at least: status,start"])
    rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in reader]
    options.setdefault("home_terminal_tz", "America/Chicago")
    return build_log(rows, **options)


def to_json_dict(log: DutyLog) -> dict[str, Any]:
    """Serialize a DutyLog back into the JSON input format."""
    tz = ZoneInfo(log.home_terminal_tz)
    return {
        "driver": log.driver,
        "home_terminal_tz": log.home_terminal_tz,
        "cycle": log.cycle,
        "short_haul": log.short_haul,
        "day_start_hour": log.day_start_hour,
        "events": [
            {
                "status": e.status.value,
                "start": e.start.astimezone(tz).isoformat(timespec="minutes"),
                "end": e.end.astimezone(tz).isoformat(timespec="minutes"),
                "note": e.note,
                "adverse": e.adverse,
            }
            for e in log.events
        ],
    }
