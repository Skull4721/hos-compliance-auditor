from __future__ import annotations

from typing import Any

import pytest

from hos_auditor.engine import analyze
from hos_auditor.models import AnalysisResult, DutyLog
from hos_auditor.parsing import build_log
from hos_auditor.samples import build_events

TZ = "America/Denver"


def m(hours: float = 0, minutes: int = 0) -> float:
    """Express hours + minutes as fractional hours for step lists."""
    return hours + minutes / 60


def make_log(steps: list[tuple[Any, ...]], start: str = "2026-04-06T06:00", tz: str = TZ, **opts: Any) -> DutyLog:
    """Build a log from (status, hours[, note[, adverse]]) steps.

    A 10-hour off-duty period is NOT added automatically: tests state what
    they need. The parser assumes the driver is rested at the log start.
    """
    return build_log(build_events(start, list(steps), tz), home_terminal_tz=tz, **opts)


def run(steps: list[tuple[Any, ...]], **kwargs: Any) -> AnalysisResult:
    return analyze(make_log(steps, **kwargs))


def rules_of(result: AnalysisResult, include_provisional: bool = False) -> list[str]:
    return [v.rule_id for v in result.violations if include_provisional or not v.provisional]


def over(result: AnalysisResult, rule_id: str) -> int:
    return sum(v.minutes_over for v in result.violations if v.rule_id == rule_id)


@pytest.fixture
def tz() -> str:
    return TZ
