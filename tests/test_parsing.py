from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from hos_auditor.models import DutyStatus
from hos_auditor.parsing import (
    LogValidationError,
    build_log,
    parse_bool,
    parse_csv,
    parse_json,
    parse_status,
    to_json_dict,
)

TZ = "America/Chicago"


def rec(status: str, start: str, end: str | None = None, **extra) -> dict:
    data = {"status": status, "start": start, **extra}
    if end is not None:
        data["end"] = end
    return data


def issues_of(records: list[dict], **opts) -> list[str]:
    with pytest.raises(LogValidationError) as info:
        build_log(records, home_terminal_tz=opts.pop("tz", TZ), **opts)
    return info.value.issues


def test_naive_times_are_read_in_home_terminal_zone():
    log = build_log([rec("OFF", "2026-04-06T00:00", "2026-04-06T06:00")], home_terminal_tz=TZ)
    assert log.start == datetime(2026, 4, 6, 5, 0, tzinfo=UTC)  # CDT is UTC-5


def test_offset_times_are_kept():
    log = build_log([rec("D", "2026-04-06T06:00Z", "2026-04-06T07:00+00:00")], home_terminal_tz=TZ)
    assert log.events[0].minutes == 60


def test_missing_end_is_taken_from_next_start_and_as_of():
    log = build_log(
        [rec("OFF", "2026-04-06T00:00"), rec("D", "2026-04-06T06:00")],
        home_terminal_tz=TZ,
        as_of="2026-04-06T08:00",
    )
    assert [e.minutes for e in log.events] == [360, 120]


def test_last_record_needs_an_end():
    assert any("needs an end time" in i for i in issues_of([rec("OFF", "2026-04-06T00:00")]))


def test_gap_is_rejected():
    issues = issues_of(
        [rec("OFF", "2026-04-06T00:00", "2026-04-06T06:00"), rec("D", "2026-04-06T06:15", "2026-04-06T07:00")]
    )
    assert any("gap of 0h 15m" in i for i in issues)


def test_overlap_is_rejected():
    issues = issues_of(
        [rec("OFF", "2026-04-06T00:00", "2026-04-06T06:00"), rec("D", "2026-04-06T05:30", "2026-04-06T07:00")]
    )
    assert any("overlaps record 1 by 0h 30m" in i for i in issues)


def test_out_of_order_is_rejected():
    issues = issues_of(
        [rec("OFF", "2026-04-06T06:00", "2026-04-06T07:00"), rec("D", "2026-04-06T01:00", "2026-04-06T02:00")]
    )
    assert any("not in time order" in i for i in issues)


def test_end_before_start_is_rejected():
    assert any("end must be after start" in i for i in issues_of([rec("D", "2026-04-06T06:00", "2026-04-06T06:00")]))


def test_all_problems_are_reported_together():
    issues = issues_of(
        [rec("XX", "2026-04-06T00:00", "2026-04-06T01:00"), rec("D", "not a date", "2026-04-06T02:00")],
        cycle="80/8",
        day_start_hour=30,
    )
    assert len(issues) >= 4


def test_unknown_time_zone():
    assert "unknown time zone" in issues_of([rec("D", "2026-04-06T06:00", "2026-04-06T07:00")], tz="Mars/Base")[0]


def test_nonexistent_local_time_in_dst_gap():
    issues = issues_of([rec("D", "2026-03-08T02:30", "2026-03-08T04:00")])
    assert any("does not exist" in i for i in issues)


def test_ambiguous_local_time_warns():
    log = build_log([rec("D", "2026-11-01T01:30", "2026-11-01T03:00")], home_terminal_tz=TZ)
    assert any("ambiguous" in w for w in log.warnings)


def test_seconds_are_truncated_with_a_warning():
    log = build_log([rec("D", "2026-04-06T06:00:45", "2026-04-06T07:00")], home_terminal_tz=TZ)
    assert log.events[0].minutes == 60
    assert any("seconds" in w for w in log.warnings)


def test_span_limit():
    assert any("more than 31 days" in i for i in issues_of([rec("OFF", "2026-01-01T00:00", "2026-02-15T00:00")]))


def test_empty_log():
    assert issues_of([]) == ["the log has no duty-status records"]


@pytest.mark.parametrize(
    ("raw", "status"),
    [
        ("off", DutyStatus.OFF),
        ("Sleeper Berth", DutyStatus.SB),
        ("driving", DutyStatus.D),
        ("on-duty", DutyStatus.ON),
        ("4", DutyStatus.ON),
    ],
)
def test_status_aliases(raw: str, status: DutyStatus):
    assert parse_status(raw) is status


def test_parse_bool():
    assert parse_bool("Yes") is True
    assert parse_bool("") is False
    assert parse_bool(None) is False
    with pytest.raises(ValueError, match="true/false"):
        parse_bool("maybe")


def test_bad_short_haul_value():
    assert any(
        "short_haul" in i for i in issues_of([rec("D", "2026-04-06T06:00", "2026-04-06T07:00")], short_haul="maybe")
    )


def test_adverse_on_non_driving_record_warns():
    log = build_log([rec("ON", "2026-04-06T06:00", "2026-04-06T07:00", adverse=True)], home_terminal_tz=TZ)
    assert any("adverse flag only matters" in w for w in log.warnings)


def test_parse_json_object_and_overrides():
    text = json.dumps(
        {"home_terminal_tz": TZ, "cycle": "60/7", "events": [rec("D", "2026-04-06T06:00", "2026-04-06T07:00")]}
    )
    assert parse_json(text).cycle == "60/7"
    assert parse_json(text, cycle="70/8").cycle == "70/8"


def test_parse_json_bare_list():
    log = parse_json(json.dumps([rec("D", "2026-04-06T06:00-05:00", "2026-04-06T07:00-05:00")]))
    assert log.home_terminal_tz == TZ


def test_parse_json_errors():
    with pytest.raises(LogValidationError, match="invalid JSON"):
        parse_json("{nope")
    with pytest.raises(LogValidationError, match="events"):
        parse_json('{"foo": 1}')


def test_parse_csv_with_bom_and_flags():
    text = (
        "\ufeffStatus,Start,End,Note,Adverse\n"
        "D,2026-04-06T06:00,2026-04-06T07:00,Snow,yes\n"
        "OFF,2026-04-06T07:00,2026-04-06T17:00,,\n"
    )
    log = parse_csv(text.encode("utf-8"), home_terminal_tz=TZ)
    assert log.events[0].adverse is True
    assert log.events[0].note == "Snow"


def test_parse_csv_needs_header():
    with pytest.raises(LogValidationError, match="header"):
        parse_csv("D,2026-04-06T06:00,2026-04-06T07:00\n")


def test_round_trip_to_json():
    log = build_log([rec("D", "2026-04-06T06:00", "2026-04-06T07:00", note="x")], home_terminal_tz=TZ, driver="Test")
    again = parse_json(json.dumps(to_json_dict(log)))
    assert again.events == log.events
    assert again.driver == "Test"


def test_log_start_warnings():
    on_start = build_log([rec("D", "2026-04-06T06:00", "2026-04-06T07:00")], home_terminal_tz=TZ)
    assert any("starts on duty" in w for w in on_start.warnings)
    off_start = build_log([rec("OFF", "2026-04-06T06:00", "2026-04-06T07:00")], home_terminal_tz=TZ)
    assert any("starts off duty" in w for w in off_start.warnings)


def test_as_of_before_last_end():
    issues = issues_of([rec("D", "2026-04-06T06:00", "2026-04-06T07:00")], as_of="2026-04-06T06:30")
    assert any("as_of is before" in i for i in issues)
