"""Draw each day as a paper-logbook style 24-hour grid (49 CFR 395.8(g)).

Pure string building, no dependencies. Rows follow the paper log order:
1 Off Duty, 2 Sleeper Berth, 3 Driving, 4 On Duty (not driving). Minutes
that broke a rule are shaded red on the driving row. Days with a daylight
saving change are drawn 23 or 25 hours wide so the line stays honest.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

from hos_auditor.models import AnalysisResult, DutyStatus
from hos_auditor.report import hhmm
from hos_auditor.rules import RULE_11, RULE_14, RULE_BREAK, RULE_CYCLE_60, RULE_CYCLE_70

ROWS = [DutyStatus.OFF, DutyStatus.SB, DutyStatus.D, DutyStatus.ON]
ROW_LABELS = ["1. Off Duty", "2. Sleeper Berth", "3. Driving", "4. On Duty (ND)"]
LEFT = 118
ROW_H = 30
TOP = 26
PX_PER_MIN = 0.5  # 30 px per hour
TOTAL_W = 70

RULE_SHORT = {
    RULE_11.id: "11-hr",
    RULE_14.id: "14-hr",
    RULE_BREAK.id: "30-min",
    RULE_CYCLE_70.id: "70/8",
    RULE_CYCLE_60.id: "60/7",
}


def _hour_label(hour: int) -> str:
    if hour == 0:
        return "Mid"
    if hour == 12:
        return "Noon"
    return str(hour % 12)


def _runs(minutes: list[int]) -> list[tuple[int, int]]:
    """Collapse sorted minute indexes into [start, end) runs."""
    out: list[tuple[int, int]] = []
    for m in minutes:
        if out and out[-1][1] == m:
            out[-1] = (out[-1][0], m + 1)
        else:
            out.append((m, m + 1))
    return out


def render_day(result: AnalysisResult, day_index: int) -> str:
    log = result.log
    tz = ZoneInfo(log.home_terminal_tz)
    recap = result.recap[day_index]
    begin = datetime(recap.day.year, recap.day.month, recap.day.day, tzinfo=tz) + timedelta(hours=log.day_start_hour)
    day_len = recap.day_minutes
    t0 = log.start

    def offset(moment: datetime) -> int:
        return int((moment - t0).total_seconds() // 60)

    base = offset(begin)  # minute index (relative to log start) of the day's first minute
    grid_w = day_len * PX_PER_MIN
    width = LEFT + grid_w + TOTAL_W + 8
    height = TOP + ROW_H * 4 + 26

    parts: list[str] = []
    summary = (
        f"Log grid for {recap.day:%A %B %d %Y}: driving {hhmm(recap.driving)}, on duty not driving "
        f"{hhmm(recap.on_duty_not_driving)}, sleeper {hhmm(recap.sleeper)}, off duty {hhmm(recap.off_duty)}."
    )
    day_violations: dict[str, list[int]] = {}
    for rule_id, minutes in result.violation_minutes.items():
        inside = sorted(m - base for m in minutes if base <= m < base + day_len)
        if inside:
            day_violations[rule_id] = inside
    if day_violations:
        summary += " Violations: " + ", ".join(RULE_SHORT.get(r, r) for r in day_violations) + "."

    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" class="loggrid" viewBox="0 0 {width:.0f} {height}" '
        f'width="{width:.0f}" height="{height}" role="img" aria-label="{escape(summary)}">'
    )
    parts.append(f"<title>{escape(summary)}</title>")
    parts.append(f'<rect x="{LEFT}" y="{TOP}" width="{grid_w:.1f}" height="{ROW_H * 4}" class="g-bg"/>')

    # Violation shading (behind the grid lines), driving row plus a top marker.
    all_bad = sorted({m for mins in day_violations.values() for m in mins})
    for a, b in _runs(all_bad):
        x = LEFT + a * PX_PER_MIN
        w = max((b - a) * PX_PER_MIN, 1.5)
        rules_here = [RULE_SHORT.get(r, r) for r, mins in day_violations.items() if any(a <= m < b for m in mins)]
        label = escape(f"Violation ({', '.join(rules_here)}): {hhmm(b - a)}")
        parts.append(
            f'<rect x="{x:.1f}" y="{TOP + ROW_H * 2}" width="{w:.1f}" height="{ROW_H}" class="g-viol">'
            f"<title>{label}</title></rect>"
        )
        parts.append(f'<rect x="{x:.1f}" y="{TOP - 6}" width="{w:.1f}" height="4" class="g-viol-mark"/>')

    # Row separators and labels.
    for i, label in enumerate(ROW_LABELS):
        y = TOP + i * ROW_H
        parts.append(f'<text x="6" y="{y + ROW_H / 2 + 4:.0f}" class="g-label">{label}</text>')
        parts.append(f'<line x1="{LEFT}" y1="{y}" x2="{LEFT + grid_w:.1f}" y2="{y}" class="g-line"/>')
    parts.append(
        f'<line x1="{LEFT}" y1="{TOP + ROW_H * 4}" x2="{LEFT + grid_w:.1f}" y2="{TOP + ROW_H * 4}" class="g-line"/>'
    )

    # Hour lines, quarter-hour ticks and labels at real local clock hours.
    hours = day_len // 60
    for h in range(hours + 1):
        x = LEFT + h * 60 * PX_PER_MIN
        local = (begin.astimezone(ZoneInfo("UTC")) + timedelta(hours=h)).astimezone(tz)
        parts.append(f'<line x1="{x:.1f}" y1="{TOP}" x2="{x:.1f}" y2="{TOP + ROW_H * 4}" class="g-hour"/>')
        parts.append(f'<text x="{x:.1f}" y="{TOP - 9}" class="g-hlabel">{_hour_label(local.hour)}</text>')
        if h == hours:
            break
        for q in (15, 30, 45):
            xq = x + q * PX_PER_MIN
            tick = 10 if q == 30 else 6
            for r in range(4):
                y = TOP + r * ROW_H
                parts.append(f'<line x1="{xq:.1f}" y1="{y}" x2="{xq:.1f}" y2="{y + tick}" class="g-tick"/>')

    # The duty-status line.
    path: list[str] = []
    last_y: float | None = None
    for event in log.events:
        a = max(offset(event.start) - base, 0)
        b = min(offset(event.end) - base, day_len)
        if b <= 0 or a >= day_len:
            continue
        y = TOP + ROWS.index(event.status) * ROW_H + ROW_H / 2
        x1 = LEFT + a * PX_PER_MIN
        x2 = LEFT + b * PX_PER_MIN
        if last_y is None:
            path.append(f"M{x1:.1f},{y:.1f}")
        elif last_y != y:
            path.append(f"V{y:.1f}")
        path.append(f"H{x2:.1f}")
        last_y = y
    if path:
        parts.append(f'<path d="{" ".join(path)}" class="g-status"/>')
    # Re-draw violating driving in red on top of the black line.
    drive_y = TOP + 2 * ROW_H + ROW_H / 2
    for a, b in _runs(all_bad):
        parts.append(
            f'<line x1="{LEFT + a * PX_PER_MIN:.1f}" y1="{drive_y:.1f}" x2="{LEFT + b * PX_PER_MIN:.1f}" '
            f'y2="{drive_y:.1f}" class="g-viol-line"/>'
        )

    # Totals column.
    totals = [recap.off_duty, recap.sleeper, recap.driving, recap.on_duty_not_driving]
    tx = LEFT + grid_w + 10
    parts.append(f'<text x="{tx + 6:.1f}" y="{TOP - 9}" class="g-hlabel g-left">Total</text>')
    for i, total in enumerate(totals):
        y = TOP + i * ROW_H + ROW_H / 2 + 4
        parts.append(f'<text x="{tx:.1f}" y="{y:.0f}" class="g-total">{hhmm(total)}</text>')
    logged = sum(totals)
    footer = f"{hhmm(logged)} logged of {hhmm(day_len)}"
    if day_len != 1440:
        footer += " (daylight saving change)"
    parts.append(f'<text x="{LEFT}" y="{TOP + ROW_H * 4 + 18}" class="g-foot">{escape(footer)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def render_all(result: AnalysisResult) -> list[str]:
    return [render_day(result, i) for i in range(len(result.recap))]
