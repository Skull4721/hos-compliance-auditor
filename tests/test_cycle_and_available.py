"""60/70-hour cycle, 34-hour restart, available-now summary and recap."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from hos_auditor.rules import RULE_CYCLE_60, RULE_CYCLE_70

from conftest import TZ, m, over, rules_of, run

H = 60


def days_of(on_duty_hours: float, count: int) -> list[tuple]:
    """`count` 24-hour days, each with `on_duty_hours` of legal work starting 06:00."""
    steps: list[tuple] = []
    for _ in range(count):
        drive = min(on_duty_hours - 1, 10)
        first = min(drive, 5)
        steps += [("ON", on_duty_hours - drive), ("D", first)]
        if drive > first:
            steps += [("OFF", 0.5), ("D", drive - first), ("OFF", 24 - on_duty_hours - 0.5)]
        else:
            steps += [("OFF", 24 - on_duty_hours)]
    return steps


def test_exactly_70_hours_in_8_days_is_legal():
    steps = days_of(10, 7)  # 70h
    result = run(steps)
    assert rules_of(result) == []
    assert result.available.cycle_left == 0
    assert result.available.limiting_factor == "70/8 cycle"
    assert result.available.can_drive_for == 0


def test_one_minute_of_driving_past_70_hours():
    steps = [*days_of(10, 7), ("D", m(0, 1)), ("OFF", 12)]
    result = run(steps)
    assert rules_of(result) == [RULE_CYCLE_70.id]
    assert over(result, RULE_CYCLE_70.id) == 1


def test_on_duty_not_driving_past_70_hours_is_not_a_violation():
    steps = [*days_of(10, 7), ("ON", 2, "Paperwork at terminal"), ("OFF", 12)]
    assert rules_of(run(steps)) == []


def test_hours_roll_off_after_8_days():
    # Days 1-7 at 10h = 70h. Day 8 off. Day 9: day 1 has rolled off -> 10h back.
    steps = [*days_of(10, 7), ("OFF", 24), *days_of(10, 1)]
    assert rules_of(run(steps)) == []


def test_60_hour_7_day_cycle():
    steps = [*days_of(10, 6), ("D", m(0, 1)), ("OFF", 12)]
    result = run(steps, cycle="60/7")
    assert rules_of(result) == [RULE_CYCLE_60.id]
    assert "60 hours" in result.violations[0].explanation
    assert rules_of(run(steps, cycle="70/8")) == []


def restart_week(rest_hours: float) -> list[tuple]:
    steps = days_of(11, 6)  # 66h; each day ends with 13h off
    steps[-1] = ("OFF", rest_hours)
    return [*steps, *days_of(11, 1)]


def test_restart_of_exactly_34_hours_resets_the_cycle():
    result = run(restart_week(34))
    assert rules_of(result) == []
    assert any(n.kind == "restart" for n in result.notices)
    assert any(d.restart_completed for d in result.recap)


def test_restart_of_33_hours_59_minutes_does_not_reset():
    result = run(restart_week(m(33, 59)))
    assert RULE_CYCLE_70.id in rules_of(result)
    assert not any(n.kind == "restart" for n in result.notices)


def test_sleeper_berth_time_counts_toward_a_restart():
    steps = days_of(11, 6)
    steps[-1] = ("OFF", 10)
    steps += [("SB", 10), ("OFF", 14)]  # 34 hours of OFF/SB
    steps += days_of(11, 1)
    assert rules_of(run(steps)) == []


def test_cycle_violation_sample_shape():
    steps = [("OFF", 12), *days_of(10, 7), ("ON", 0.5), ("D", 3), ("OFF", 10)]
    result = run(steps, start="2026-04-05T18:00")
    assert rules_of(result) == [RULE_CYCLE_70.id]
    v = result.violations[0]
    assert v.minutes_over == 3 * H
    assert v.severity == "violation"
    assert v.start == datetime(2026, 4, 13, 6, 30, tzinfo=ZoneInfo(TZ))


# ---------------------------------------------------------------- recap


def test_recap_totals_and_available_tomorrow():
    result = run([("OFF", 12), *days_of(10, 7)], start="2026-04-05T18:00")
    work_days = [d for d in result.recap if d.on_duty_total]
    assert len(work_days) == 7
    assert all(d.on_duty_total == 10 * H for d in work_days)
    assert [d.cycle_total // H for d in work_days] == [10, 20, 30, 40, 50, 60, 70]
    # Tomorrow's 8-day window keeps today and the previous 6 days.
    assert [d.available_tomorrow // H for d in work_days] == [60, 50, 40, 30, 20, 10, 0]
    for d in result.recap[1:-1]:
        assert d.driving + d.on_duty_not_driving + d.sleeper + d.off_duty == d.day_minutes


def test_recap_after_restart_starts_over():
    result = run(restart_week(34))
    last = result.recap[-1]
    assert last.cycle_total == 11 * H
    assert last.available_tomorrow == 70 * H - 11 * H


def test_carrier_day_start_hour_moves_the_day_boundary():
    steps = [("D", 4), ("OFF", 20)]
    result = run(steps, start="2026-04-06T04:00", day_start_hour=6)
    # 04:00-06:00 belongs to the carrier day that started 06:00 Apr 5.
    assert [(d.day.isoformat(), d.driving) for d in result.recap if d.driving] == [
        ("2026-04-05", 2 * H),
        ("2026-04-06", 2 * H),
    ]


# ---------------------------------------------------------------- available now


def test_available_mid_shift():
    result = run([("ON", 1), ("D", 4), ("OFF", 0.5), ("D", 2)])
    a = result.available
    assert a.drive_left == 5 * H
    assert a.window_left == 14 * H - m(7, 30) * H
    assert a.break_due_in == 6 * H  # 2h driven since the break
    assert a.can_drive_for == 5 * H
    assert a.limiting_factor == "11-hour driving limit"
    assert a.reset_complete_at is not None
    assert "Driving since" in a.current_status


def test_available_limited_by_the_break():
    a = run([("D", 7)]).available
    assert a.break_due_in == 60
    assert a.limiting_factor == "30-minute break"
    assert a.can_drive_for == 60


def test_available_after_a_full_reset_is_fresh():
    a = run([("D", 6), ("OFF", 0.5), ("D", 5), ("OFF", 10)]).available
    assert (a.drive_left, a.window_left) == (11 * H, 14 * H)
    assert a.break_due_in == 8 * H
    assert a.reset_complete_at is None


def test_available_while_resting_shows_reset_and_restart_times():
    result = run([("D", 6), ("OFF", 0.5), ("D", 5), ("OFF", 4)])
    a = result.available
    tz = ZoneInfo(TZ)
    rest_start = datetime(2026, 4, 6, 17, 30, tzinfo=tz)
    assert a.reset_complete_at == datetime(2026, 4, 7, 3, 30, tzinfo=tz)
    assert a.restart_complete_at.astimezone(tz) == datetime(2026, 4, 8, 3, 30, tzinfo=tz)
    assert a.drive_left == 0
    assert any("10-hour reset completes" in h for h in a.hints)
    assert rest_start < a.reset_complete_at


def test_available_after_restart_has_full_cycle():
    a = run([*days_of(11, 6), ("OFF", 34)]).available
    assert a.cycle_left == 70 * H


def test_short_haul_available_has_no_break_clock():
    a = run([("ON", 1), ("D", 9)], short_haul=True).available
    assert a.break_due_in is None
    assert any("Short-haul" in h for h in a.hints)


def test_log_that_is_only_rest():
    result = run([("OFF", 40)])
    assert result.violations == []
    assert result.available.drive_left == 11 * H
    assert result.available.cycle_left == 70 * H
