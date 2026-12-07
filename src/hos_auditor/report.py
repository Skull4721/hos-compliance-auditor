"""Turn an AnalysisResult into plain JSON-friendly data (API, CLI, templates)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from hos_auditor.models import AnalysisResult
from hos_auditor.rules import CYCLES


def hhmm(minutes: int | None) -> str:
    if minutes is None:
        return "n/a"
    sign = "-" if minutes < 0 else ""
    minutes = abs(minutes)
    return f"{sign}{minutes // 60}:{minutes % 60:02d}"


def result_to_dict(result: AnalysisResult) -> dict[str, Any]:
    tz = ZoneInfo(result.log.home_terminal_tz)

    def iso(value: datetime | None) -> str | None:
        return None if value is None else value.astimezone(tz).isoformat(timespec="minutes")

    def local(value: datetime | None) -> str | None:
        return None if value is None else value.astimezone(tz).strftime("%a %b %d, %H:%M")

    a = result.available
    cycle = CYCLES[result.log.cycle]
    return {
        "compliant": result.compliant,
        "home_terminal_tz": result.log.home_terminal_tz,
        "cycle": result.log.cycle,
        "short_haul": result.log.short_haul,
        "violations": [
            {
                "rule_id": v.rule_id,
                "title": v.title,
                "citation": v.citation,
                "start": iso(v.start),
                "end": iso(v.end),
                "start_local": local(v.start),
                "end_local": local(v.end),
                "minutes_over": v.minutes_over,
                "over": hhmm(v.minutes_over),
                "severity": v.severity,
                "provisional": v.provisional,
                "explanation": v.explanation,
            }
            for v in result.violations
        ],
        "available": {
            "as_of": iso(a.as_of),
            "as_of_local": local(a.as_of),
            "reset_complete_at_local": local(a.reset_complete_at),
            "restart_complete_at_local": local(a.restart_complete_at),
            "current_status": a.current_status,
            "drive_left": hhmm(a.drive_left),
            "window_left": hhmm(a.window_left),
            "cycle_left": hhmm(a.cycle_left),
            "break_due_in": hhmm(a.break_due_in),
            "can_drive_for": hhmm(a.can_drive_for),
            "minutes": {
                "drive_left": a.drive_left,
                "window_left": a.window_left,
                "cycle_left": a.cycle_left,
                "break_due_in": a.break_due_in,
                "can_drive_for": a.can_drive_for,
            },
            "limiting_factor": a.limiting_factor,
            "reset_complete_at": iso(a.reset_complete_at),
            "restart_complete_at": iso(a.restart_complete_at),
            "adverse_extension_active": a.adverse_extension_active,
            "hints": a.hints,
        },
        "recap": [
            {
                "date": d.day.isoformat(),
                "driving": hhmm(d.driving),
                "on_duty_not_driving": hhmm(d.on_duty_not_driving),
                "sleeper": hhmm(d.sleeper),
                "off_duty": hhmm(d.off_duty),
                "on_duty_total": hhmm(d.on_duty_total),
                "cycle_total": hhmm(d.cycle_total),
                "available_tomorrow": hhmm(d.available_tomorrow),
                "restart_completed": d.restart_completed,
                "day_minutes": d.day_minutes,
            }
            for d in result.recap
        ],
        "cycle_limit": hhmm(cycle.limit_minutes),
        "splits": [s.description for s in result.splits],
        "notices": [{"kind": n.kind, "message": n.message, "citation": n.citation} for n in result.notices],
    }
