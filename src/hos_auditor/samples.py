"""Built-in sample logs (fictional driver, fictional loads).

Each sample is built from a start time and a list of (status, duration)
steps so the shape of the week is easy to read and to change. Run
`python scripts/generate_samples.py` to write them to samples/*.json.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

HOME_TZ = "America/Denver"

Step = tuple[str, float] | tuple[str, float, str] | tuple[str, float, str, bool]


def build_events(start: str, steps: list[Step], tz_name: str = HOME_TZ) -> list[dict[str, Any]]:
    """Turn (status, hours[, note[, adverse]]) steps into contiguous records."""
    tz = ZoneInfo(tz_name)
    cursor = datetime.fromisoformat(start).replace(tzinfo=tz)
    events: list[dict[str, Any]] = []
    for step in steps:
        status, hours = step[0], step[1]
        note = step[2] if len(step) > 2 else ""
        adverse = step[3] if len(step) > 3 else False
        # Add in UTC so durations stay exact across DST changes.
        end = (cursor.astimezone(ZoneInfo("UTC")) + timedelta(minutes=round(hours * 60))).astimezone(tz)
        record: dict[str, Any] = {
            "status": status,
            "start": cursor.isoformat(timespec="minutes"),
            "end": end.isoformat(timespec="minutes"),
        }
        if note:
            record["note"] = note
        if adverse:
            record["adverse"] = True
        events.append(record)
        cursor = end
    return events


def standard_day(drive_a: float = 5, drive_b: float = 4.5, rest: float | None = None) -> list[Step]:
    """Pre-trip, drive, 30-minute break, drive, post-trip, then rest to fill 24h."""
    on_duty = 0.5 + drive_a + 0.5 + drive_b + 0.5
    steps: list[Step] = [
        ("ON", 0.5, "Pre-trip inspection"),
        ("D", drive_a),
        ("OFF", 0.5, "30-minute break"),
        ("D", drive_b),
        ("ON", 0.5, "Post-trip / unload"),
    ]
    steps.append(("OFF", rest if rest is not None else 24 - on_duty))
    return steps


@dataclass(frozen=True)
class Sample:
    key: str
    title: str
    description: str
    expect: str  # one-line expected result, shown in the UI and checked in tests

    def as_dict(self) -> dict[str, Any]:
        return SAMPLE_BUILDERS[self.key]()


def _log(events: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "driver": "Sample Driver (fictional)",
        "home_terminal_tz": HOME_TZ,
        "cycle": "70/8",
        "short_haul": False,
        "day_start_hour": 0,
        **extra,
        "events": events,
    }


def clean_week() -> dict[str, Any]:
    steps: list[Step] = [("OFF", 12, "Home time")]
    for _ in range(5):
        steps += standard_day()
    steps += [("OFF", 24)]
    return _log(build_events("2026-04-05T18:00", steps))


def eleven_hour_violation() -> dict[str, Any]:
    steps: list[Step] = [("OFF", 12)]
    steps += standard_day()
    steps += [
        ("ON", 0.5, "Pre-trip inspection"),
        ("D", 6),
        ("OFF", 0.5, "30-minute break"),
        ("D", 5.5, "Pushed to make the delivery window"),
        ("ON", 0.5, "Unload"),
        ("OFF", 11),
    ]
    return _log(build_events("2026-04-05T18:00", steps))


def missed_break() -> dict[str, Any]:
    steps: list[Step] = [("OFF", 12)]
    steps += standard_day()
    steps += [
        ("ON", 0.5, "Pre-trip inspection"),
        ("D", 9, "No break taken"),
        ("ON", 1, "Unload"),
        ("OFF", 13.5),
    ]
    return _log(build_events("2026-04-05T18:00", steps))


def split_correct() -> dict[str, Any]:
    steps: list[Step] = [
        ("OFF", 12),
        ("ON", 0.5, "Pre-trip inspection"),
        ("D", 5),
        ("OFF", 0.5, "30-minute break"),
        ("D", 3),
        ("ON", 1, "Live unload"),
        ("SB", 8, "Sleeper berth, first half of 8/2 split"),
        ("D", 3),
        ("OFF", 2, "Off duty, second half of 8/2 split"),
        ("D", 5),
        ("ON", 0.5, "Fuel"),
        ("D", 2),
        ("OFF", 11),
    ]
    return _log(build_events("2026-04-05T18:00", steps))


def split_wrong() -> dict[str, Any]:
    steps: list[Step] = [
        ("OFF", 12),
        ("ON", 0.5, "Pre-trip inspection"),
        ("D", 5),
        ("OFF", 0.5, "30-minute break"),
        ("D", 3),
        ("ON", 1, "Live unload"),
        ("SB", 7, "Sleeper berth, 7 hours"),
        ("D", 3),
        ("OFF", 2, "Off duty 2 hours: 7 + 2 = 9, not 10"),
        ("D", 5),
        ("OFF", 11),
    ]
    return _log(build_events("2026-04-05T18:00", steps))


def cycle_violation() -> dict[str, Any]:
    steps: list[Step] = [("OFF", 12)]
    for _ in range(7):
        # 10 hours on duty per day: 1 + 5 + 4 (+ 30-minute off-duty break)
        steps += [("ON", 1, "Pre-trip / load"), ("D", 5), ("OFF", 0.5, "Break"), ("D", 4), ("OFF", 13.5)]
    steps += [("ON", 0.5, "Pre-trip inspection"), ("D", 3, "Day 8: no cycle hours left"), ("OFF", 10)]
    return _log(build_events("2026-04-05T18:00", steps))


def restart() -> dict[str, Any]:
    steps: list[Step] = [("OFF", 12)]
    for _ in range(6):
        steps += standard_day(5, 5, rest=13)  # 11 hours on duty a day
    steps[-1] = ("OFF", 34, "34-hour restart")
    for _ in range(2):
        steps += standard_day(5, 5, rest=13)
    return _log(build_events("2026-04-05T18:00", steps))


def adverse_conditions() -> dict[str, Any]:
    steps: list[Step] = [
        ("OFF", 12),
        ("ON", 0.5, "Pre-trip inspection"),
        ("D", 6),
        ("OFF", 0.5, "30-minute break"),
        ("D", 5, "I-90 closed by a sudden whiteout; detour", True),
        ("D", 1.5, "Adverse conditions: reached safe parking", True),
        ("ON", 0.5, "Post-trip"),
        ("OFF", 12),
    ]
    return _log(build_events("2026-04-05T18:00", steps))


def short_haul_day() -> dict[str, Any]:
    steps: list[Step] = [("OFF", 12)]
    for _ in range(3):
        steps += [
            ("ON", 1, "Load at the terminal"),
            ("D", 9, "Local deliveries, no 30-minute break"),
            ("ON", 1),
            ("OFF", 13),
        ]
    return _log(build_events("2026-04-05T18:00", steps), short_haul=True)


SAMPLE_BUILDERS = {
    "clean_week": clean_week,
    "eleven_hour_violation": eleven_hour_violation,
    "missed_30_min_break": missed_break,
    "split_sleeper_correct": split_correct,
    "split_sleeper_wrong": split_wrong,
    "cycle_70_violation": cycle_violation,
    "restart_34_hour": restart,
    "adverse_conditions": adverse_conditions,
    "short_haul": short_haul_day,
}

SAMPLES: dict[str, Sample] = {
    s.key: s
    for s in [
        Sample("clean_week", "Clean week", "Five 10.5-hour days with breaks, then a weekend off.", "No violations"),
        Sample(
            "eleven_hour_violation",
            "11-hour violation",
            "Second day: 11.5 hours of driving to make a delivery window.",
            "11-hour limit exceeded by 0:30",
        ),
        Sample(
            "missed_30_min_break",
            "Missed 30-minute break",
            "Second day: 9 hours of straight driving.",
            "30-minute break violation, 1:00 of driving past 8 hours",
        ),
        Sample(
            "split_sleeper_correct",
            "Split sleeper (8/2) done right",
            "8 hours in the sleeper and a 2-hour off-duty break pair up, so 18 hours of driving between full "
            "resets stay legal.",
            "No violations; one valid split pair",
        ),
        Sample(
            "split_sleeper_wrong",
            "Split sleeper done wrong",
            "7 hours in the sleeper plus 2 hours off adds up to 9, not 10, so the periods do not pair.",
            "11-hour and 14-hour violations",
        ),
        Sample(
            "cycle_70_violation",
            "70-hour cycle violation",
            "Seven 10-hour days in a row, then driving on day 8 with no hours left.",
            "70-hour / 8-day violation on day 8",
        ),
        Sample(
            "restart_34_hour",
            "34-hour restart",
            "Six 11-hour days (66 hours), an exact 34-hour restart, then two more days.",
            "No violations; restart resets the cycle",
        ),
        Sample(
            "adverse_conditions",
            "Adverse driving conditions",
            "12.5 hours of driving after a surprise road closure, using the 2-hour extension.",
            "No violations; adverse extension applied",
        ),
        Sample(
            "short_haul",
            "150 air-mile short haul",
            "Local days with 9 hours of driving and no 30-minute break, released within 14 hours.",
            "No violations; short-haul drivers are excepted from the break",
        ),
    ]
}
