"""Typed data structures shared by the parser, the engine and the web layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum


class DutyStatus(StrEnum):
    """The four duty statuses of 49 CFR 395.8(b), in paper-log row order."""

    OFF = "OFF"  # line 1, off duty
    SB = "SB"  # line 2, sleeper berth
    D = "D"  # line 3, driving
    ON = "ON"  # line 4, on duty (not driving)

    @property
    def is_rest(self) -> bool:
        """Off duty or sleeper berth: time that can count toward a reset."""
        return self in (DutyStatus.OFF, DutyStatus.SB)

    @property
    def is_on_duty(self) -> bool:
        """Driving and on-duty-not-driving both count toward the 60/70 cycle."""
        return self in (DutyStatus.D, DutyStatus.ON)

    @property
    def label(self) -> str:
        return {
            DutyStatus.OFF: "Off Duty",
            DutyStatus.SB: "Sleeper Berth",
            DutyStatus.D: "Driving",
            DutyStatus.ON: "On Duty (not driving)",
        }[self]


@dataclass(frozen=True)
class Event:
    """One duty-status record. start/end are timezone-aware datetimes."""

    status: DutyStatus
    start: datetime
    end: datetime
    note: str = ""
    adverse: bool = False

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


@dataclass(frozen=True)
class DutyLog:
    """A validated, contiguous duty-status log."""

    events: tuple[Event, ...]
    home_terminal_tz: str
    cycle: str = "70/8"
    short_haul: bool = False
    day_start_hour: int = 0
    driver: str = ""
    warnings: tuple[str, ...] = ()

    @property
    def start(self) -> datetime:
        return self.events[0].start

    @property
    def end(self) -> datetime:
        return self.events[-1].end


@dataclass
class Violation:
    rule_id: str
    title: str
    citation: str
    start: datetime  # first minute of driving past the limit
    end: datetime  # end of the last violating minute
    minutes_over: int  # driving minutes past the limit
    severity: str
    explanation: str
    provisional: bool = False  # could still be cured by a later split-sleeper rest


@dataclass
class SplitPair:
    first_start: datetime
    first_end: datetime
    second_start: datetime
    second_end: datetime
    first_minutes: int
    second_minutes: int
    description: str


@dataclass
class Notice:
    """Informational finding that is not itself a violation."""

    kind: str
    message: str
    citation: str = ""


@dataclass
class AvailableNow:
    as_of: datetime
    current_status: str
    drive_left: int  # minutes left on the 11-hour clock
    window_left: int  # minutes left in the 14-hour window
    cycle_left: int  # minutes left in the 60/70-hour cycle
    break_due_in: int | None  # driving minutes until a 30-minute break is needed
    can_drive_for: int  # min of the above
    limiting_factor: str
    reset_complete_at: datetime | None  # when a 10-hour reset would complete
    restart_complete_at: datetime  # when a 34-hour restart would complete
    adverse_extension_active: bool
    hints: list[str] = field(default_factory=list)


@dataclass
class DayRecap:
    day: date
    driving: int
    on_duty_not_driving: int
    sleeper: int
    off_duty: int
    on_duty_total: int  # driving + on duty not driving
    cycle_total: int  # on-duty minutes in the cycle window ending this day
    available_tomorrow: int  # limit minus the on-duty minutes that stay in the window
    restart_completed: bool
    day_minutes: int  # 1440, or 1380/1500 on DST change days


@dataclass
class AnalysisResult:
    log: DutyLog
    violations: list[Violation]
    available: AvailableNow
    recap: list[DayRecap]
    splits: list[SplitPair]
    notices: list[Notice]
    violation_minutes: dict[str, set[int]]  # rule id -> minute indexes (for drawing)

    @property
    def compliant(self) -> bool:
        return not any(not v.provisional for v in self.violations)
