"""The HOS rules engine.

How it works
------------
1. The log is expanded into a one-minute timeline (UTC minutes since the
   first record). Working in elapsed UTC minutes makes daylight saving time
   and midnight crossings a non-issue for duration math; local time is only
   used to decide which calendar day a minute belongs to.
2. Maximal runs of rest (OFF and/or SB) are found. A run of 10 hours or more
   is a full reset (49 CFR 395.3(a)(1)) and splits the log into duty periods
   ("shifts").
3. Inside each shift, rest runs of 2 hours or more are candidate split-sleeper
   periods (49 CFR 395.1(g)(1)(ii)). They are paired in time order. Each pair
   creates a new "calculation point" at the end of its first period; the
   11-hour and 14-hour limits are then measured from there, and both members
   of every pair are left out of the 14-hour window.
4. Every driving minute is checked against the 11-hour, 14-hour, 30-minute
   break and 60/70-hour rules. Only driving can violate these rules: on-duty
   work after a limit is allowed (395.3 says "may not drive").
5. Violating minutes are grouped per rule and duty period.

Interpretations (documented in the README as well)
-------------------------------------------------
* A rest run qualifies as the "7-hour" half of a split if it *includes* at
  least 7 consecutive hours of sleeper berth; adjoining off-duty time in the
  same run counts toward the 10-hour total (FMCSA summary: "the other
  includes at least 7 consecutive hours in the sleeper berth").
* When a rest period could pair with more than one earlier period, the
  pairing that produces the fewest violation minutes wins, and on a tie the
  latest first period wins because it leaves the most time going forward
  (FMCSA HOS FAQ 4, Nov. 19, 2020). This choice is made greedily, one pair at
  a time.
* A 10-hour reset may serve as the second half of a pair, which removes the
  earlier qualifying period from the 14-hour window (as in FMCSA's split
  sleeper berth examples). A reset is never used as the first half.
* Adverse driving conditions (395.1(b)(1)) extend the 11-hour and 14-hour
  limits by 2 hours for a calculation period once a driving record flagged
  "adverse" has been encountered in it. The 30-minute break and the 60/70
  limits are not extended.
* The 60/70-hour cycle uses 24-hour days starting at `day_start_hour` in the
  home-terminal time zone (395.2 "7 consecutive days"), so the period is the
  current day plus the previous 6 (or 7) days.
* A 34-hour restart is any run of 34+ consecutive hours of OFF and/or SB.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from hos_auditor import rules as R
from hos_auditor.models import (
    AnalysisResult,
    AvailableNow,
    DayRecap,
    DutyLog,
    DutyStatus,
    Event,
    Notice,
    SplitPair,
    Violation,
)

D = DutyStatus.D
SB = DutyStatus.SB


@dataclass(frozen=True)
class RestRun:
    """A maximal stretch of OFF/SB minutes, [start, end) in minute indexes."""

    start: int
    end: int
    sb_max: int  # longest consecutive sleeper-berth stretch inside the run

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass
class Shift:
    """A duty period between full 10-hour resets."""

    index: int
    start: int
    end: int
    quals: list[RestRun]
    terminal_reset: RestRun | None
    pairs: list[tuple[RestRun, RestRun]] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return self.terminal_reset is None


@dataclass
class CalcState:
    start: int
    driving: int
    window: int
    adverse: bool


@dataclass
class Timeline:
    t0: datetime
    n: int
    status: list[DutyStatus]
    adverse: list[bool]

    def at(self, minute: int) -> datetime:
        return self.t0 + timedelta(minutes=minute)


def valid_pair(a: RestRun, b: RestRun) -> bool:
    """49 CFR 395.1(g)(1)(ii)(A)-(B): two periods, each at least 2 hours,
    together at least 10 hours, one of them including 7+ consecutive hours
    in the sleeper berth."""
    return (
        a.length >= R.SPLIT_MIN_PERIOD
        and b.length >= R.SPLIT_MIN_PERIOD
        and a.length + b.length >= R.SPLIT_MIN_TOTAL
        and (a.sb_max >= R.SPLIT_MIN_SLEEPER or b.sb_max >= R.SPLIT_MIN_SLEEPER)
    )


def build_timeline(log: DutyLog) -> Timeline:
    t0 = log.start
    n = int((log.end - t0).total_seconds() // 60)
    status: list[DutyStatus] = [DutyStatus.OFF] * n
    adverse = [False] * n
    for event in log.events:
        a = int((event.start - t0).total_seconds() // 60)
        b = int((event.end - t0).total_seconds() // 60)
        status[a:b] = [event.status] * (b - a)
        if event.adverse:
            adverse[a:b] = [True] * (b - a)
    return Timeline(t0, n, status, adverse)


def find_rest_runs(tl: Timeline) -> list[RestRun]:
    runs: list[RestRun] = []
    m = 0
    while m < tl.n:
        if not tl.status[m].is_rest:
            m += 1
            continue
        start = m
        sb_max = sb_cur = 0
        while m < tl.n and tl.status[m].is_rest:
            sb_cur = sb_cur + 1 if tl.status[m] is SB else 0
            sb_max = max(sb_max, sb_cur)
            m += 1
        runs.append(RestRun(start, m, sb_max))
    return runs


def find_shifts(tl: Timeline, runs: list[RestRun]) -> list[Shift]:
    """Split the timeline into duty periods separated by 10+ hour rests.

    If the log begins with rest, the driver is assumed rested and the first
    shift starts when that rest ends.
    """
    leading = runs[0] if runs and runs[0].start == 0 else None
    begin = leading.end if leading else 0
    shifts: list[Shift] = []
    for run in runs:
        if run is leading or run.length < R.RESET_OFF_DUTY:
            continue
        if run.start > begin:
            shifts.append(Shift(len(shifts), begin, run.start, [], run))
        begin = run.end
    if begin < tl.n:
        shifts.append(Shift(len(shifts), begin, tl.n, [], None))
    for shift in shifts:
        shift.quals = [
            r
            for r in runs
            if r is not leading and r.start >= shift.start and r.end <= shift.end and r.length >= R.SPLIT_MIN_PERIOD
        ]
    return shifts


def _calc_bounds(shift: Shift, pairs: list[tuple[RestRun, RestRun]]) -> list[tuple[int, int]]:
    """Calculation periods: each starts at a calculation point and ends where
    the second period of the next pair begins."""
    starts = [shift.start] + [p1.end for p1, _ in pairs]
    ends = [p2.start for _, p2 in pairs] + [shift.end]
    return [(s, min(e, shift.end)) for s, e in zip(starts, ends, strict=True)]


def evaluate_shift(
    tl: Timeline,
    shift: Shift,
    pairs: list[tuple[RestRun, RestRun]],
    until: int | None = None,
) -> tuple[dict[int, dict[str, int]], CalcState]:
    """Check the 11- and 14-hour limits for one shift under a set of pairs.

    Returns {minute: {rule_id: calc_start}} for violating driving minutes and
    the state of the last calculation period.
    """
    limit = shift.end if until is None else min(until, shift.end)
    excluded = bytearray(tl.n)
    for p1, p2 in pairs:
        for run in (p1, p2):
            excluded[run.start : run.end] = b"\x01" * run.length
    hits: dict[int, dict[str, int]] = defaultdict(dict)
    state = CalcState(shift.start, 0, 0, False)
    status, adverse = tl.status, tl.adverse
    for cs, ce in _calc_bounds(shift, pairs):
        driving = window = 0
        ext = False
        for m in range(cs, min(ce, limit)):
            st = status[m]
            if not excluded[m]:
                window += 1
            if st is D:
                if adverse[m]:
                    ext = True
                driving += 1
                bonus = R.ADVERSE_EXTENSION if ext else 0
                if driving > R.DRIVING_LIMIT + bonus:
                    hits[m][R.RULE_11.id] = cs
                if window > R.WINDOW_LIMIT + bonus:
                    hits[m][R.RULE_14.id] = cs
        state = CalcState(cs, driving, window, ext)
    return hits, state


def pair_shift(tl: Timeline, shift: Shift) -> list[tuple[RestRun, RestRun]]:
    """Greedy split-sleeper pairing in time order (see module docstring)."""
    pairs: list[tuple[RestRun, RestRun]] = []
    cp = shift.start
    seconds = list(shift.quals)
    if shift.terminal_reset is not None:
        seconds.append(shift.terminal_reset)
    for j, second in enumerate(seconds):
        candidates = [q for q in shift.quals[:j] if q.start >= cp and valid_pair(q, second)]
        if not candidates:
            continue

        def cost(first: RestRun, second: RestRun = second) -> tuple[int, int]:
            hits, _ = evaluate_shift(tl, shift, [*pairs, (first, second)], until=second.start)
            return (sum(len(v) for v in hits.values()), -first.start)

        best = min(candidates, key=cost)
        pairs.append((best, second))
        cp = best.end
    return pairs


@dataclass
class _Core:
    tl: Timeline
    shifts: list[Shift]
    runs: list[RestRun]
    hits: dict[str, dict[int, int]]  # rule -> minute -> context (calc start / break start)
    break_state: tuple[int, int]  # (driving since break, current non-driving run)
    final_calc: CalcState | None
    day_index: list[int]
    days: list[tuple[date, int, int, int]]  # (date, start idx, end idx, full day length)
    cycle_by_day: dict[int, int]
    restart_days: set[int]
    restart_minutes: list[int]
    cycle_now: int
    short_haul_exempt: dict[int, bool]


def _local_days(log: DutyLog, tl: Timeline) -> tuple[list[int], list[tuple[date, int, int, int]]]:
    """Map minutes to carrier 24-hour periods in the home-terminal zone."""
    tz = ZoneInfo(log.home_terminal_tz)
    shift = timedelta(hours=log.day_start_hour)

    def period_start(d: date) -> datetime:
        return datetime(d.year, d.month, d.day, tzinfo=tz) + shift

    first_day = (tl.t0.astimezone(tz) - shift).date()
    days: list[tuple[date, int, int, int]] = []
    day_index = [0] * tl.n
    d = first_day
    while True:
        begin_dt = period_start(d)
        end_dt = period_start(d + timedelta(days=1))
        a = max(0, int((begin_dt - tl.t0).total_seconds() // 60))
        b = min(tl.n, int((end_dt - tl.t0).total_seconds() // 60))
        if a >= tl.n:
            break
        # Subtract in UTC: Python ignores DST when both sides share a tzinfo.
        full = int((end_dt.astimezone(UTC) - begin_dt.astimezone(UTC)).total_seconds() // 60)
        idx = len(days)
        days.append((d, a, b, full))
        day_index[a:b] = [idx] * (b - a)
        d += timedelta(days=1)
    return day_index, days


def _core(log: DutyLog) -> _Core:
    tl = build_timeline(log)
    runs = find_rest_runs(tl)
    shifts = find_shifts(tl, runs)
    hits: dict[str, dict[int, int]] = defaultdict(dict)

    # --- 11-hour and 14-hour limits, with split-sleeper pairing ------------
    final_calc: CalcState | None = None
    for shift in shifts:
        shift.pairs = pair_shift(tl, shift)
        shift_hits, state = evaluate_shift(tl, shift, shift.pairs)
        for minute, by_rule in shift_hits.items():
            for rule_id, calc_start in by_rule.items():
                hits[rule_id][minute] = calc_start
        if shift.is_open:
            final_calc = state

    shift_of = [-1] * tl.n
    for shift in shifts:
        shift_of[shift.start : shift.end] = [shift.index] * (shift.end - shift.start)

    # --- 150 air-mile short-haul: exempt from the 30-minute break ----------
    # 395.3(a)(3)(ii) excepts drivers who qualify under 395.1(e)(1); one
    # condition is release within 14 consecutive hours (395.1(e)(1)(ii)).
    short_haul_exempt = {s.index: log.short_haul and (s.end - s.start) <= R.SHORT_HAUL_MAX_SHIFT for s in shifts}

    # --- 30-minute break: 395.3(a)(3)(ii) -----------------------------------
    since_break = 0
    non_driving = R.BREAK_LENGTH  # the log is assumed to start rested
    break_start = 0
    for m in range(tl.n):
        if tl.status[m] is D:
            if non_driving >= R.BREAK_LENGTH:
                since_break = 0
                break_start = m
            non_driving = 0
            since_break += 1
            if since_break > R.BREAK_AFTER_DRIVING and not short_haul_exempt.get(shift_of[m], False):
                hits[R.RULE_BREAK.id][m] = break_start
        else:
            non_driving += 1

    # --- 60/70-hour cycle and 34-hour restart: 395.3(b), (c) ----------------
    cycle = R.CYCLES[log.cycle]
    rule = R.cycle_rule(cycle)
    day_index, days = _local_days(log, tl)
    on_by_day: dict[int, int] = defaultdict(int)
    cycle_by_day: dict[int, int] = {}
    restart_days: set[int] = set()
    restart_minutes: list[int] = []
    rest_len = 0
    current_day = -1

    def cycle_sum(day: int) -> int:
        return sum(on_by_day[k] for k in range(day - cycle.days + 1, day + 1))

    for m in range(tl.n):
        day = day_index[m]
        if day != current_day:
            if current_day >= 0:
                cycle_by_day[current_day] = cycle_sum(current_day)
            current_day = day
        st = tl.status[m]
        if st.is_rest:
            rest_len += 1
            if rest_len == R.RESTART_LENGTH:
                on_by_day.clear()
                restart_days.add(day)
                restart_minutes.append(m + 1)
        else:
            rest_len = 0
            on_by_day[day] += 1
            if st is D and cycle_sum(day) > cycle.limit_minutes:
                hits[rule.id][m] = day
    if current_day >= 0:
        cycle_by_day[current_day] = cycle_sum(current_day)
    cycle_now = cycle_sum(day_index[-1]) if tl.n else 0

    return _Core(
        tl=tl,
        shifts=shifts,
        runs=runs,
        hits=hits,
        break_state=(since_break, non_driving),
        final_calc=final_calc,
        day_index=day_index,
        days=days,
        cycle_by_day=cycle_by_day,
        restart_days=restart_days,
        restart_minutes=restart_minutes,
        cycle_now=cycle_now,
        short_haul_exempt=short_haul_exempt,
    )


def _synthetic_partner(log: DutyLog, core: _Core) -> DutyLog | None:
    """A log extended with the rest period that would complete a split.

    Used to mark 11/14-hour violations at the end of an unfinished log as
    provisional: they could still be cured by a qualifying rest period.
    """
    if not core.shifts or not core.shifts[-1].is_open or log.events[-1].status.is_rest:
        return None
    quals = core.shifts[-1].quals
    if not quals:
        return None
    last = quals[-1]
    if last.sb_max >= R.SPLIT_MIN_SLEEPER:
        status = DutyStatus.OFF
        minutes = max(R.SPLIT_MIN_PERIOD, R.SPLIT_MIN_TOTAL - last.length)
    else:
        status = DutyStatus.SB
        minutes = max(R.SPLIT_MIN_SLEEPER, R.SPLIT_MIN_TOTAL - last.length)
    extra = Event(status, log.end, log.end + timedelta(minutes=minutes), "synthetic")
    return replace(log, events=(*log.events, extra))


def _fmt(minutes: int) -> str:
    sign = "-" if minutes < 0 else ""
    minutes = abs(minutes)
    return f"{sign}{minutes // 60}:{minutes % 60:02d}"


def _group(minutes: list[int], key_of: dict[int, int]) -> list[list[int]]:
    """Group sorted violation minutes that share a context key."""
    groups: dict[int, list[int]] = defaultdict(list)
    for m in sorted(minutes):
        groups[key_of[m]].append(m)
    return list(groups.values())


def _build_violations(log: DutyLog, core: _Core, provisional: dict[str, set[int]]) -> list[Violation]:
    tl = core.tl
    tz = ZoneInfo(log.home_terminal_tz)
    cycle = R.CYCLES[log.cycle]

    def when(minute: int) -> str:
        return tl.at(minute).astimezone(tz).strftime("%a %b %d %H:%M")

    out: list[Violation] = []
    for rule_id, by_minute in core.hits.items():
        if rule_id in (R.RULE_11.id, R.RULE_14.id, R.RULE_BREAK.id):
            groups = _group(list(by_minute), by_minute)
        else:
            shift_key = {m: next((s.index for s in core.shifts if s.start <= m < s.end), -1) for m in by_minute}
            groups = _group(list(by_minute), shift_key)
        for mins in groups:
            first, last = mins[0], mins[-1]
            over = len(mins)
            context = by_minute[first]
            prov = bool(mins) and all(m in provisional.get(rule_id, set()) for m in mins)
            if rule_id == R.RULE_11.id:
                rule = R.RULE_11
                text = (
                    f"Driving went past 11 hours in the duty period counted from {when(context)}. "
                    f"{_fmt(over)} of driving happened after the limit, starting {when(first)}."
                )
            elif rule_id == R.RULE_14.id:
                rule = R.RULE_14
                text = (
                    f"The 14-hour window counted from {when(context)} had closed "
                    f"(paired split-sleeper rest is not counted). {_fmt(over)} of driving happened after "
                    f"it closed, starting {when(first)}."
                )
            elif rule_id == R.RULE_BREAK.id:
                rule = R.RULE_BREAK
                text = (
                    f"8 hours of driving were reached without a 30-minute non-driving interruption "
                    f"(driving block began {when(context)}). The driver kept driving for {_fmt(over)} "
                    f"from {when(first)} before a break."
                )
            else:
                rule = R.cycle_rule(cycle)
                day = core.days[context][0]
                text = (
                    f"On-duty time in the {cycle.days}-day period ending {day:%a %b %d} passed "
                    f"{cycle.limit_minutes // 60} hours. {_fmt(over)} of driving happened after the "
                    f"limit, starting {when(first)}. A 34-hour restart would have reset the cycle."
                )
            if prov:
                text += " This is at the end of the log and could still be cured by a qualifying split-sleeper rest."
            out.append(
                Violation(
                    rule_id=rule.id,
                    title=rule.title,
                    citation=rule.citation,
                    start=tl.at(first),
                    end=tl.at(last + 1),
                    minutes_over=over,
                    severity=R.severity(over),
                    explanation=text,
                    provisional=prov,
                )
            )
    out.sort(key=lambda v: (v.start, v.rule_id))
    return out


def _recap(log: DutyLog, core: _Core) -> list[DayRecap]:
    tl = core.tl
    cycle = R.CYCLES[log.cycle]
    totals: dict[int, dict[DutyStatus, int]] = defaultdict(lambda: defaultdict(int))
    for m in range(tl.n):
        totals[core.day_index[m]][tl.status[m]] += 1
    recap: list[DayRecap] = []
    for idx, (day, _a, _b, full) in enumerate(core.days):
        t = totals[idx]
        staying = _staying(core, idx, cycle.days)
        recap.append(
            DayRecap(
                day=day,
                driving=t[DutyStatus.D],
                on_duty_not_driving=t[DutyStatus.ON],
                sleeper=t[DutyStatus.SB],
                off_duty=t[DutyStatus.OFF],
                on_duty_total=t[DutyStatus.D] + t[DutyStatus.ON],
                cycle_total=core.cycle_by_day.get(idx, 0),
                available_tomorrow=max(0, cycle.limit_minutes - staying),
                restart_completed=idx in core.restart_days,
                day_minutes=full,
            )
        )
    return recap


def _staying(core: _Core, idx: int, days: int) -> int:
    """On-duty minutes (after the latest restart) in the days that remain in
    tomorrow's cycle window: today and the previous days-2 days."""
    tl = core.tl
    restart_at = max((m for m in core.restart_minutes if core.day_index[min(m, tl.n - 1)] <= idx), default=0)
    first_day = idx - days + 2
    total = 0
    for m in range(restart_at, tl.n):
        day = core.day_index[m]
        if day > idx:
            break
        if day >= first_day and tl.status[m].is_on_duty:
            total += 1
    return total


def _available(log: DutyLog, core: _Core) -> AvailableNow:
    tl = core.tl
    tz = ZoneInfo(log.home_terminal_tz)
    cycle = R.CYCLES[log.cycle]
    last_event = log.events[-1]
    as_of = log.end
    trailing = core.runs[-1] if core.runs and core.runs[-1].end == tl.n else None
    hints: list[str] = []

    if (trailing is not None and trailing.length >= R.RESET_OFF_DUTY) or core.final_calc is None:
        drive_left, window_left, ext = R.DRIVING_LIMIT, R.WINDOW_LIMIT, False
    else:
        calc = core.final_calc
        bonus = R.ADVERSE_EXTENSION if calc.adverse else 0
        drive_left = R.DRIVING_LIMIT + bonus - calc.driving
        window_left = R.WINDOW_LIMIT + bonus - calc.window
        ext = calc.adverse

    restart_done = trailing is not None and trailing.length >= R.RESTART_LENGTH
    cycle_left = cycle.limit_minutes if restart_done else cycle.limit_minutes - core.cycle_now

    since_break, non_driving = core.break_state
    open_shift = core.shifts[-1] if core.shifts and core.shifts[-1].is_open else None
    exempt = open_shift is not None and core.short_haul_exempt.get(open_shift.index, False)
    if exempt:
        break_due: int | None = None
    else:
        break_due = R.BREAK_AFTER_DRIVING - (0 if non_driving >= R.BREAK_LENGTH else since_break)

    limits = {
        "11-hour driving limit": drive_left,
        "14-hour window": window_left,
        f"{cycle.key} cycle": cycle_left,
    }
    if break_due is not None:
        limits["30-minute break"] = break_due
    factor = min(limits, key=lambda k: limits[k])
    can_drive = max(0, limits[factor])

    rest_start = tl.at(trailing.start) if trailing is not None else as_of
    reset_at = None
    if trailing is None or trailing.length < R.RESET_OFF_DUTY:
        reset_at = rest_start + timedelta(minutes=R.RESET_OFF_DUTY)
    restart_at = rest_start + timedelta(minutes=R.RESTART_LENGTH)

    if trailing is not None and trailing.length < R.RESET_OFF_DUTY:
        hints.append(
            f"Resting for {_fmt(trailing.length)}; a 10-hour reset completes at "
            f"{reset_at.astimezone(tz):%a %H:%M} if you stay off duty."  # type: ignore[union-attr]
        )
    if open_shift is not None and open_shift.quals:
        last = open_shift.quals[-1]
        paired_as_first = any(p1 is last for p1, _ in open_shift.pairs)
        if not paired_as_first:
            if last.sb_max >= R.SPLIT_MIN_SLEEPER:
                need = max(R.SPLIT_MIN_PERIOD, R.SPLIT_MIN_TOTAL - last.length)
                kind = "off duty or sleeper berth"
            else:
                need = max(R.SPLIT_MIN_SLEEPER, R.SPLIT_MIN_TOTAL - last.length)
                kind = "consecutive sleeper berth"
            hints.append(
                f"The {_fmt(last.length)} rest that ended {tl.at(last.end).astimezone(tz):%a %H:%M} can still "
                f"pair: {_fmt(need)} of {kind} would complete a split and recalculate the clocks from "
                f"{tl.at(last.end).astimezone(tz):%a %H:%M} ({R.CITE_SPLIT})."
            )
    if exempt:
        hints.append(
            "Short-haul flag is on: no 30-minute break is required as long as you are released within "
            f"14 hours of coming on duty ({R.CITE_SHORT_HAUL})."
        )
    if cycle_left <= 0:
        hints.append("No cycle hours left: only a 34-hour restart or hours rolling off will free up driving time.")

    return AvailableNow(
        as_of=as_of,
        current_status=f"{last_event.status.label} since {last_event.start.astimezone(tz):%a %b %d %H:%M}",
        drive_left=max(0, drive_left),
        window_left=max(0, window_left),
        cycle_left=max(0, cycle_left),
        break_due_in=None if break_due is None else max(0, break_due),
        can_drive_for=can_drive,
        limiting_factor=factor,
        reset_complete_at=reset_at,
        restart_complete_at=restart_at,
        adverse_extension_active=ext,
        hints=hints,
    )


def _notices(log: DutyLog, core: _Core) -> tuple[list[SplitPair], list[Notice]]:
    tl = core.tl
    tz = ZoneInfo(log.home_terminal_tz)

    def when(minute: int) -> str:
        return tl.at(minute).astimezone(tz).strftime("%a %b %d %H:%M")

    splits: list[SplitPair] = []
    notices: list[Notice] = [Notice("data", w) for w in log.warnings]
    paired: set[RestRun] = set()
    for shift in core.shifts:
        for p1, p2 in shift.pairs:
            paired.update((p1, p2))
            splits.append(
                SplitPair(
                    first_start=tl.at(p1.start),
                    first_end=tl.at(p1.end),
                    second_start=tl.at(p2.start),
                    second_end=tl.at(p2.end),
                    first_minutes=p1.length,
                    second_minutes=p2.length,
                    description=(
                        f"{_fmt(p1.length)} rest from {when(p1.start)} paired with {_fmt(p2.length)} rest "
                        f"from {when(p2.start)}. Clocks recalculated from {when(p1.end)}; neither period "
                        f"counts against the 14-hour window."
                    ),
                )
            )
        for q in shift.quals:
            if q not in paired and q.sb_max >= R.SPLIT_MIN_SLEEPER and q.end < tl.n:
                notices.append(
                    Notice(
                        "split",
                        f"The {_fmt(q.length)} sleeper-berth period from {when(q.start)} was not paired with a "
                        f"qualifying 2-hour-plus rest, so it counts against the 14-hour window.",
                        R.CITE_SPLIT,
                    )
                )
        if log.short_haul and (shift.end - shift.start) > R.SHORT_HAUL_MAX_SHIFT and not shift.is_open:
            notices.append(
                Notice(
                    "short_haul",
                    f"The duty period that began {when(shift.start)} lasted {_fmt(shift.end - shift.start)}, "
                    "more than 14 hours, so the 150 air-mile short-haul exception does not apply to it: a full "
                    "record of duty status and the 30-minute break are required.",
                    R.CITE_SHORT_HAUL,
                )
            )
    for m in core.restart_minutes:
        notices.append(
            Notice(
                "restart",
                f"34-hour restart completed at {when(m)}; the {log.cycle} cycle starts over.",
                R.CITE_RESTART,
            )
        )
    first_adverse = next((m for m in range(tl.n) if tl.adverse[m] and tl.status[m] is D), None)
    if first_adverse is not None:
        notices.append(
            Notice(
                "adverse",
                f"Adverse driving conditions were logged starting {when(first_adverse)}. The 11-hour and 14-hour "
                "limits were extended by up to 2 hours for that duty period. The carrier should keep a note "
                "of what the conditions were and why they could not be known before dispatch.",
                R.CITE_ADVERSE,
            )
        )
    return splits, notices


def analyze(log: DutyLog) -> AnalysisResult:
    """Audit a validated log. Pure function: no I/O."""
    core = _core(log)

    provisional: dict[str, set[int]] = {}
    synthetic = _synthetic_partner(log, core)
    if synthetic is not None:
        alt = _core(synthetic)
        for rule_id in (R.RULE_11.id, R.RULE_14.id):
            original = set(core.hits.get(rule_id, {}))
            cured = original - set(alt.hits.get(rule_id, {}))
            if cured:
                provisional[rule_id] = cured

    violations = _build_violations(log, core, provisional)
    splits, notices = _notices(log, core)
    violation_minutes = {rule_id: set(minutes) for rule_id, minutes in core.hits.items() if minutes}
    return AnalysisResult(
        log=log,
        violations=violations,
        available=_available(log, core),
        recap=_recap(log, core),
        splits=splits,
        notices=notices,
        violation_minutes=violation_minutes,
    )
