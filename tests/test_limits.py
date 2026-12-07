"""Boundary tests for the 11-hour, 14-hour, 30-minute break and adverse rules."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from hos_auditor.engine import analyze
from hos_auditor.parsing import build_log
from hos_auditor.rules import RULE_11, RULE_14, RULE_BREAK

from conftest import TZ, m, over, rules_of, run

# ---------------------------------------------------------------- 11 hours


def eleven(drive_minutes_after_break: int) -> list[tuple]:
    """6:00 + break + more driving. Total driving = 360 + extra minutes."""
    return [
        ("D", 6),
        ("OFF", 0.5),
        ("D", m(0, drive_minutes_after_break)),
        ("OFF", 12),
    ]


def test_exactly_11_hours_is_legal():
    result = run(eleven(300))
    assert rules_of(result) == []


def test_11_hours_and_1_minute_is_a_nominal_violation():
    result = run(eleven(301))
    assert rules_of(result) == [RULE_11.id]
    v = result.violations[0]
    assert v.minutes_over == 1
    assert v.severity == "nominal"
    # The violation starts at the 661st driving minute: 06:00 + 6h + 30m + 5h = 17:30 local.
    assert v.start == datetime(2026, 4, 6, 17, 30, tzinfo=ZoneInfo(TZ))
    assert "11 hours" in v.explanation


def test_on_duty_work_after_11_hours_of_driving_is_not_a_violation():
    result = run([("D", 6), ("OFF", 0.5), ("D", 5), ("ON", 2, "Unload after limit"), ("OFF", 12)])
    assert rules_of(result) == []


def test_severity_tiers():
    assert run(eleven(314)).violations[0].severity == "nominal"  # 14 minutes over
    assert run(eleven(315)).violations[0].severity == "violation"  # 15 minutes over
    egregious = run([("D", 7), ("OFF", 0.5), ("D", m(7, 1)), ("OFF", 12)])
    assert next(v for v in egregious.violations if v.rule_id == RULE_11.id).severity == "egregious"


# ---------------------------------------------------------------- 14 hours


def window(extra_minutes: int) -> list[tuple]:
    """3h on duty + 30m break + ... so driving ends at the 14:00 mark + extra."""
    return [
        ("ON", 3, "Waiting at shipper"),
        ("D", 5),
        ("OFF", 1, "Lunch: off duty does not stop the 14-hour clock"),
        ("D", 3),
        ("ON", 1),
        ("D", m(1, extra_minutes)),
        ("OFF", 12),
    ]


def test_driving_until_exactly_the_14th_hour_is_legal():
    assert rules_of(run(window(0))) == []


def test_driving_one_minute_past_the_14th_hour_is_a_violation():
    result = run(window(1))
    assert rules_of(result) == [RULE_14.id]
    assert over(result, RULE_14.id) == 1


def test_off_duty_inside_the_window_does_not_extend_it():
    # 6 hours off in the middle (less than 2+7 split, no sleeper): window still closes.
    result = run([("D", 5), ("OFF", 6), ("D", 4), ("OFF", 12)])
    assert rules_of(result) == [RULE_14.id]
    assert over(result, RULE_14.id) == 60


def test_on_duty_after_the_14th_hour_is_not_a_violation():
    result = run([("ON", 4), ("D", 5), ("OFF", 0.5), ("D", 4.5), ("ON", 3, "Paperwork after window"), ("OFF", 12)])
    assert rules_of(result) == []


def test_ten_hours_off_resets_both_clocks():
    result = run([("D", 6), ("OFF", 0.5), ("D", 5), ("OFF", 10), ("D", 6), ("OFF", 0.5), ("D", 5), ("OFF", 12)])
    assert rules_of(result) == []


def test_nine_hours_59_off_does_not_reset():
    result = run([("D", 6), ("OFF", 0.5), ("D", 5), ("OFF", m(9, 59)), ("D", 1), ("OFF", 12)])
    assert set(rules_of(result)) == {RULE_11.id, RULE_14.id}


# ---------------------------------------------------------------- 30-minute break


def test_8_hours_of_driving_then_exactly_30_minutes_off_is_legal():
    assert rules_of(run([("D", 8), ("OFF", 0.5), ("D", 3), ("OFF", 12)])) == []


def test_29_minute_break_does_not_count():
    result = run([("D", 8), ("OFF", m(0, 29)), ("D", 2), ("OFF", 12)])
    assert rules_of(result) == [RULE_BREAK.id]
    assert over(result, RULE_BREAK.id) == 120


def test_8_hours_1_minute_without_a_break():
    result = run([("D", m(8, 1)), ("OFF", 12)])
    assert rules_of(result) == [RULE_BREAK.id]
    assert result.violations[0].minutes_over == 1


def test_on_duty_not_driving_counts_as_the_break():
    assert rules_of(run([("D", 8), ("ON", 0.5, "Fuel and inspect"), ("D", 3), ("OFF", 12)])) == []


def test_off_duty_then_on_duty_consecutively_counts_as_the_break():
    # FMCSA example 5: 15 minutes off duty followed by 15 minutes on duty.
    assert rules_of(run([("D", 8), ("OFF", 0.25), ("ON", 0.25), ("D", 3), ("OFF", 12)])) == []


def test_two_separate_15_minute_stops_do_not_add_up():
    result = run([("D", 4), ("OFF", 0.25), ("D", 4), ("OFF", 0.25), ("D", 1), ("OFF", 12)])
    assert rules_of(result) == [RULE_BREAK.id]
    assert over(result, RULE_BREAK.id) == 60


def test_break_is_cumulative_driving_not_on_duty_time():
    # 5 hours on duty first does not start the 8-hour break clock.
    assert rules_of(run([("ON", 5), ("D", 8), ("OFF", 12)])) == []


def test_short_haul_is_excepted_from_the_break():
    steps = [("ON", 1), ("D", 9), ("ON", 1), ("OFF", 13)]
    assert rules_of(run(steps)) == [RULE_BREAK.id]
    assert rules_of(run(steps, short_haul=True)) == []


def test_short_haul_lost_when_duty_day_exceeds_14_hours():
    steps = [("ON", 2), ("D", 9), ("OFF", 3), ("ON", m(0, 30)), ("OFF", 12)]
    result = run(steps, short_haul=True)
    assert RULE_BREAK.id in rules_of(result)
    assert any(n.kind == "short_haul" for n in result.notices)


# ---------------------------------------------------------------- adverse conditions


def test_adverse_conditions_allow_up_to_13_hours_of_driving():
    steps = [("D", 6), ("OFF", 0.5), ("D", 1), ("D", 6, "Whiteout, detour", True), ("OFF", 12)]
    result = run(steps)
    assert rules_of(result) == []
    assert any(n.kind == "adverse" for n in result.notices)


def test_adverse_conditions_one_minute_past_13_hours():
    steps = [("D", 6), ("OFF", 0.5), ("D", 1), ("D", m(6, 1), "Whiteout", True), ("OFF", 12)]
    result = run(steps)
    assert rules_of(result) == [RULE_11.id]
    assert over(result, RULE_11.id) == 1


def test_adverse_conditions_extend_the_window_to_16_hours():
    steps = [("ON", 4), ("D", 6), ("OFF", 0.5), ("D", 1), ("D", m(4, 30), "Crash closure", True), ("OFF", 12)]
    # Window: 4 + 6 + 0.5 + 1 + 4.5 = 16:00 exactly; driving 11:30 <= 13.
    assert rules_of(run(steps)) == []


def test_adverse_flag_does_not_cure_minutes_driven_before_it_was_encountered():
    # 11:15 of normal driving, then adverse conditions start: the first 15 minutes over count.
    steps = [("D", 6), ("OFF", 0.5), ("D", m(5, 15)), ("D", 1, "Fog bank", True), ("OFF", 12)]
    result = run(steps)
    assert rules_of(result) == [RULE_11.id]
    assert over(result, RULE_11.id) == 15


def test_adverse_conditions_do_not_extend_the_30_minute_break():
    result = run([("D", 8), ("D", 1, "Ice storm", True), ("OFF", 12)])
    assert rules_of(result) == [RULE_BREAK.id]


def test_adverse_extension_shows_in_available_now():
    result = run([("D", 6), ("OFF", 0.5), ("D", 2, "Snow squall", True)])
    a = result.available
    assert a.adverse_extension_active
    assert a.drive_left == 13 * 60 - 8 * 60
    assert a.window_left == 16 * 60 - (8 * 60 + 30)


# ---------------------------------------------------------------- midnight / DST


def test_driving_across_midnight_is_one_continuous_period():
    result = run([("D", 6), ("OFF", 0.5), ("D", m(5, 1)), ("OFF", 12)], start="2026-04-06T18:00")
    assert rules_of(result) == [RULE_11.id]
    assert over(result, RULE_11.id) == 1


def _wall_clock_log(records: list[tuple[str, str, str]]):
    return analyze(
        build_log(
            [{"status": st, "start": a, "end": b} for st, a, b in records],
            home_terminal_tz=TZ,
        )
    )


def test_fall_back_night_counts_real_hours_not_wall_clock_hours():
    # DST ends 2026-11-01 at 02:00 in Denver, so 01:00-02:00 happens twice.
    # Wall clock 19:00 -> 05:30 looks like 10.5 hours but is 11.5 real hours.
    legal = [
        ("D", "2026-10-31T19:00", "2026-11-01T00:30"),  # 5:30 real
        ("OFF", "2026-11-01T00:30", "2026-11-01T01:00-06:00"),  # 0:30, first 01:00 (MDT)
        ("D", "2026-11-01T01:00-06:00", "2026-11-01T05:30"),  # 5:30 real (crosses the repeat hour)
        ("OFF", "2026-11-01T05:30", "2026-11-01T18:00"),
    ]
    assert rules_of(_wall_clock_log(legal)) == []
    over_by_one = [
        *legal[:2],
        ("D", "2026-11-01T01:00-06:00", "2026-11-01T05:31"),
        ("OFF", "2026-11-01T05:31", "2026-11-01T18:00"),
    ]
    result = _wall_clock_log(over_by_one)
    assert rules_of(result) == [RULE_11.id]
    assert over(result, RULE_11.id) == 1


def test_spring_forward_night_counts_real_hours():
    # DST starts 2026-03-08 at 02:00 in Denver. Wall clock 21:00 -> 09:31 looks
    # like 12:01 of driving but is 11:01 real.
    records = [
        ("D", "2026-03-07T21:00", "2026-03-08T01:30"),
        ("OFF", "2026-03-08T01:30", "2026-03-08T03:00"),  # 30 real minutes
        ("D", "2026-03-08T03:00", "2026-03-08T09:31"),
        ("OFF", "2026-03-08T09:31", "2026-03-08T22:00"),
    ]
    result = _wall_clock_log(records)
    assert rules_of(result) == [RULE_11.id]
    assert over(result, RULE_11.id) == 1
    lengths = {d.day.isoformat(): d.day_minutes for d in result.recap}
    assert lengths["2026-03-08"] == 23 * 60


def test_fall_back_day_is_25_hours_in_the_recap():
    result = run([("OFF", 30)], start="2026-10-31T12:00")
    lengths = {d.day.isoformat(): d.day_minutes for d in result.recap}
    assert lengths["2026-11-01"] == 25 * 60
