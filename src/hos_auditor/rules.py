"""Rule constants and citations for property-carrying CMV drivers.

Every number here comes from 49 CFR Part 395 as amended by the 2020 HOS final
rule (85 FR 33396, effective Sept. 29, 2020). Sources read while building this:

* 49 CFR 395.2  - definitions (driving time, on-duty time, adverse driving
  conditions, 7/8 consecutive days, 24-hour period).
* 49 CFR 395.3  - maximum driving time for property-carrying vehicles:
  (a)(1) 10 consecutive hours off duty before driving,
  (a)(2) 14-hour period, (a)(3)(i) 11 hours of driving,
  (a)(3)(ii) 30-minute interruption after 8 cumulative hours of driving,
  (b) 60 hours / 7 days or 70 hours / 8 days, (c) 34-hour restart.
* 49 CFR 395.1(b)(1) - adverse driving conditions (+2 hours to the driving
  limit and to the 14-hour period).
* 49 CFR 395.1(e)(1) - 150 air-mile short-haul exception.
* 49 CFR 395.1(g)(1) - sleeper berth provisions (7/3 and 8/2 splits).
* 49 CFR 395.8 - record of duty status and its graph grid.
* FMCSA HOS FAQ 4 (Nov. 19, 2020) - choosing among split-sleeper pairings.

All durations are in whole minutes because the engine works on a one-minute
timeline (see engine.py).
"""

from __future__ import annotations

from dataclasses import dataclass

HOUR = 60

# 395.3(a)(1): 10 consecutive hours off duty before driving.
RESET_OFF_DUTY = 10 * HOUR
# 395.3(a)(2): no driving after the 14th hour after coming on duty.
WINDOW_LIMIT = 14 * HOUR
# 395.3(a)(3)(i): 11 hours of driving within the 14-hour period.
DRIVING_LIMIT = 11 * HOUR
# 395.3(a)(3)(ii): no driving once 8 cumulative hours of driving have passed
# without a 30 consecutive minute interruption.
BREAK_AFTER_DRIVING = 8 * HOUR
BREAK_LENGTH = 30
# 395.3(c): 34 or more consecutive hours off duty restarts the 7/8 day period.
RESTART_LENGTH = 34 * HOUR
# 395.1(b)(1): up to 2 additional hours under adverse driving conditions.
ADVERSE_EXTENSION = 2 * HOUR
# 395.1(g)(1)(ii): split sleeper berth.
SPLIT_MIN_PERIOD = 2 * HOUR
SPLIT_MIN_SLEEPER = 7 * HOUR
SPLIT_MIN_TOTAL = 10 * HOUR
# 395.1(e)(1)(ii): short-haul drivers must be released within 14 hours.
SHORT_HAUL_MAX_SHIFT = 14 * HOUR

# FMCSA FAQ 4 severity tiers used when ranking split-sleeper pairings.
NOMINAL_THRESHOLD = 15  # under 15 minutes over is a "nominal" violation
EGREGIOUS_THRESHOLD = 3 * HOUR  # more than 3 hours over is "egregious"


@dataclass(frozen=True)
class Cycle:
    key: str
    limit_minutes: int
    days: int
    citation: str


CYCLES: dict[str, Cycle] = {
    "70/8": Cycle("70/8", 70 * HOUR, 8, "49 CFR 395.3(b)(2)"),
    "60/7": Cycle("60/7", 60 * HOUR, 7, "49 CFR 395.3(b)(1)"),
}


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    citation: str


RULE_11 = Rule("11_HOUR", "11-hour driving limit", "49 CFR 395.3(a)(3)(i)")
RULE_14 = Rule("14_HOUR", "14-hour duty window", "49 CFR 395.3(a)(2)")
RULE_BREAK = Rule("30_MIN_BREAK", "30-minute break after 8 hours of driving", "49 CFR 395.3(a)(3)(ii)")
RULE_CYCLE_70 = Rule("CYCLE_70_8", "70-hour / 8-day limit", "49 CFR 395.3(b)(2)")
RULE_CYCLE_60 = Rule("CYCLE_60_7", "60-hour / 7-day limit", "49 CFR 395.3(b)(1)")

CITE_SPLIT = "49 CFR 395.1(g)(1)(ii)"
CITE_ADVERSE = "49 CFR 395.1(b)(1)"
CITE_SHORT_HAUL = "49 CFR 395.1(e)(1)"
CITE_RESTART = "49 CFR 395.3(c)"
CITE_RODS = "49 CFR 395.8"


def cycle_rule(cycle: Cycle) -> Rule:
    return RULE_CYCLE_70 if cycle.key == "70/8" else RULE_CYCLE_60


def severity(minutes_over: int) -> str:
    """Severity tier from FMCSA HOS FAQ 4 (nominal / violation / egregious)."""
    if minutes_over < NOMINAL_THRESHOLD:
        return "nominal"
    if minutes_over > EGREGIOUS_THRESHOLD:
        return "egregious"
    return "violation"
