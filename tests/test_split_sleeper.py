"""Sleeper berth provision, 49 CFR 395.1(g)(1)(ii), including FMCSA examples.

FMCSA's published HOS examples (FMCSA-HOS-395-HOS-EXAMPLES, 2022-04-28)
describe the logs in prose. Examples 14 and 15 below are rebuilt from those
narratives: every time and total FMCSA states is reproduced, and the
assertions check the outcome FMCSA gives.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from hos_auditor.engine import RestRun, valid_pair
from hos_auditor.rules import RULE_11, RULE_14, RULE_BREAK

from conftest import TZ, m, over, rules_of, run

H = 60


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (RestRun(0, 8 * H, 8 * H), RestRun(0, 2 * H, 0), True),  # 8/2
        (RestRun(0, 7 * H, 7 * H), RestRun(0, 3 * H, 0), True),  # 7/3
        (RestRun(0, 2 * H, 0), RestRun(0, 8 * H, 8 * H), True),  # short period first
        (RestRun(0, 7 * H, 7 * H), RestRun(0, 2 * H, 0), False),  # 7 + 2 = 9
        (RestRun(0, 6 * H, 6 * H), RestRun(0, 4 * H, 0), False),  # 6/4: no 7-hour sleeper
        (RestRun(0, 8 * H, 0), RestRun(0, 2 * H, 0), False),  # 8 off duty, not sleeper
        (RestRun(0, 9 * H, 9 * H), RestRun(0, 119, 0), False),  # second period under 2 hours
        (RestRun(0, 7 * H, 7 * H), RestRun(0, 7 * H, 7 * H), True),  # 7/7
        (RestRun(0, 8 * H, 7 * H), RestRun(0, 2 * H, 0), True),  # 1h off + 7h sleeper run, + 2h
        (RestRun(0, 7 * H, 6 * H), RestRun(0, 3 * H, 0), False),  # 7h run with only 6h sleeper
        (RestRun(0, 7 * H, 419), RestRun(0, 3 * H, 0), False),  # 6:59 sleeper
    ],
)
def test_valid_pair_rules(a: RestRun, b: RestRun, expected: bool) -> None:
    assert valid_pair(a, b) is expected
    assert valid_pair(b, a) is expected


def eight_two(second_rest: float = 2, sleeper: float = 8) -> list[tuple]:
    """The classic 8/2: 8h before, 8h sleeper, 3h, 2h off, 7h."""
    return [
        ("ON", 0.5),
        ("D", 5),
        ("OFF", 0.5),
        ("D", 3),
        ("ON", 1),
        ("SB", sleeper),
        ("D", 3),
        ("OFF", second_rest),
        ("D", 5),
        ("ON", 0.5),
        ("D", 2),
        ("OFF", 11),
    ]


def test_eight_two_split_is_legal_and_reported():
    result = run(eight_two())
    assert rules_of(result) == []
    # One split from the pairing, plus the following reset paired with the 2h.
    assert len(result.splits) >= 1
    first = result.splits[0]
    assert first.first_minutes == 8 * H
    assert first.second_minutes == 2 * H


def test_same_week_without_the_split_would_violate():
    # 1h59m off instead of 2h: the periods no longer pair.
    result = run(eight_two(second_rest=m(1, 59)))
    assert RULE_11.id in rules_of(result)


def test_seven_three_split_is_legal():
    steps = [
        ("D", 5),
        ("OFF", 0.5),
        ("D", 3),
        ("SB", 7),
        ("D", 3),
        ("OFF", 3),
        ("D", 7),
        ("OFF", 11),
    ]
    assert rules_of(run(steps)) == []


def test_six_hour_sleeper_does_not_qualify():
    steps = [("D", 5), ("OFF", 0.5), ("D", 3), ("SB", 6), ("D", 3), ("OFF", 4), ("D", 5), ("OFF", 11)]
    result = run(steps)
    assert set(rules_of(result)) >= {RULE_11.id, RULE_14.id}


def test_short_period_first_then_sleeper():
    # 2h off first, then 8h sleeper: the window is recalculated from the end of the 2h.
    steps = [
        ("D", 6),
        ("OFF", 2, "First half"),
        ("D", 5),
        ("SB", 8, "Second half"),
        ("D", 6),
        ("OFF", 11),
    ]
    result = run(steps)
    assert rules_of(result) == []
    assert result.splits[0].first_minutes == 2 * H


def test_window_recalculated_from_end_of_first_period():
    # After the pair, the clocks count from the end of the 8h sleeper:
    # 3h before the 2h break + 2h after = 5h driving, 5h window.
    steps = eight_two()[:9]  # ...through the 5h drive after the 2h off
    steps[-1] = ("D", 2)
    result = run(steps)
    assert rules_of(result, include_provisional=True) == []
    a = result.available
    assert a.drive_left == 11 * H - 5 * H
    assert a.window_left == 14 * H - 5 * H


def test_qualifying_periods_are_excluded_from_the_window_both_ways():
    # 5h on duty, 8h sleeper, 5h driving, 2h off, then more: without exclusion the
    # first calculation would run 20+ hours.
    steps = [("ON", 1), ("D", 4), ("SB", 8), ("D", 5), ("OFF", 2), ("D", 4), ("OFF", 11)]
    result = run(steps)
    assert rules_of(result) == []


def test_split_where_the_combined_driving_breaks_11_hours():
    # Pair is valid, but 6h before + 6h after the sleeper = 12h in one calculation.
    steps = [("D", 6), ("SB", 8), ("D", 6), ("OFF", 2), ("D", 1), ("OFF", 11)]
    result = run(steps)
    assert RULE_11.id in rules_of(result)
    assert over(result, RULE_11.id) == 60


def test_unpaired_sleeper_at_end_of_log_is_provisional():
    # Log ends mid-split: the 14-hour window as logged has closed, but a 2h break
    # later would pair with the 8h sleeper and cure it.
    steps = [("ON", 0.5), ("D", 6), ("SB", 8), ("D", 5)]
    result = run(steps)
    assert result.compliant
    assert [v.rule_id for v in result.violations] == [RULE_14.id]
    assert result.violations[0].provisional
    assert any("can still pair" in h for h in result.available.hints)


def test_ten_hour_reset_can_complete_the_pair():
    # 7h sleeper, then a 10h reset: the sleeper drops out of the earlier window.
    steps = [("D", 5), ("OFF", 0.5), ("D", 2), ("SB", 7), ("D", 2), ("OFF", 10)]
    result = run(steps)
    # Window as counted without the sleeper: 7.5 + 2 = 9.5h, so legal.
    assert rules_of(result) == []


def test_split_sleeper_wrong_sample_has_both_violations():
    steps = [
        ("ON", 0.5),
        ("D", 5),
        ("OFF", 0.5),
        ("D", 3),
        ("ON", 1),
        ("SB", 7),
        ("D", 3),
        ("OFF", 2),
        ("D", 5),
        ("OFF", 11),
    ]
    result = run(steps)
    assert set(rules_of(result)) == {RULE_11.id, RULE_14.id}
    assert over(result, RULE_11.id) == 5 * H


def test_fmcsa_example_14_only_violation_is_the_30_minute_break():
    """FMCSA example 14: split sleeper with a 30-minute break violation 18:30-19:00 Day 1."""
    steps = [
        ("ON", 0.25),  # 10:00-10:15
        ("D", 4),  # 10:15-14:15
        ("OFF", 0.25),  # 14:15-14:30, too short to count as a break
        ("D", 4.5),  # 14:30-19:00, 8 hours reached at 18:30
        ("OFF", 3),  # 19:00-22:00, qualifying 3h period
        ("ON", 1),  # 22:00-23:00
        ("D", 1),  # 23:00-00:00
        ("ON", 0.5),  # 00:00-00:30
        ("D", 1.5),  # 00:30-02:00
        ("SB", 7),  # 02:00-09:00 Day 2, pairs with the 3h
        ("ON", 0.5),  # 09:00-09:30
        ("D", 8),  # 09:30-17:30
        ("ON", 0.5),  # 17:30-18:00, counts as the 30-minute break
        ("D", 0.5),  # 18:00-18:30
        ("OFF", 13),  # 18:30 on
    ]
    result = run(steps, start="2026-04-06T10:00")
    assert rules_of(result) == [RULE_BREAK.id]
    v = result.violations[0]
    tz = ZoneInfo(TZ)
    assert v.start == datetime(2026, 4, 6, 18, 30, tzinfo=tz)
    assert v.end == datetime(2026, 4, 6, 19, 0, tzinfo=tz)
    assert v.minutes_over == 30


def test_fmcsa_example_15_eleven_hour_violation_without_valid_split():
    """FMCSA example 15: 2h off + 7h sleeper = 9h, no valid split. 3h of driving
    remain at the end of Day 1; the 11-hour violation is 06:00-07:00 Day 2; the
    14-hour limit is reached at 07:00 but not exceeded because the 10h off duty
    that starts at 07:00 pairs with the 7h sleeper."""
    steps = [
        ("D", 5),  # 10:00-15:00
        ("OFF", 2),  # 15:00-17:00
        ("D", 3),  # 17:00-20:00 -> 8h driven, 3h left
        ("SB", 7),  # 20:00-03:00
        ("D", 4),  # 03:00-07:00
        ("OFF", 10),  # 07:00-17:00
    ]
    result = run(steps, start="2026-04-06T10:00")
    assert rules_of(result) == [RULE_11.id]
    v = result.violations[0]
    tz = ZoneInfo(TZ)
    assert v.start == datetime(2026, 4, 7, 6, 0, tzinfo=tz)
    assert v.end == datetime(2026, 4, 7, 7, 0, tzinfo=tz)


def test_chained_splits_like_fmcsa_example_16():
    """4h off pairs with a 7h sleeper, the same sleeper pairs with a later 3h off,
    and a final 7h sleeper ends the run. 21 hours of driving between full resets,
    all legal."""
    steps = [
        ("D", 5),  # 00:30-05:30
        ("OFF", 4),  # 05:30-09:30
        ("D", 6),  # 09:30-15:30
        ("ON", 0.5),  # 15:30-16:00
        ("SB", 7),  # 16:00-23:00
        ("D", 5),  # 23:00-04:00
        ("ON", 2),  # 04:00-06:00
        ("OFF", 3),  # 06:00-09:00
        ("D", 4),  # 09:00-13:00
        ("OFF", 2),  # 13:00-15:00
        ("D", 1),  # 15:00-16:00
        ("ON", 1),  # 16:00-17:00
        ("SB", 7),  # 17:00-24:00
        ("OFF", 3),
    ]
    result = run(steps, start="2026-04-06T00:30")
    assert rules_of(result) == []
    assert len(result.splits) >= 3
    total_driving = sum(d.driving for d in result.recap)
    assert total_driving == 21 * H
