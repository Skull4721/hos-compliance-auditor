# HOS Compliance Auditor

[![CI](https://github.com/Skull4721/hos-compliance-auditor/actions/workflows/ci.yml/badge.svg)](https://github.com/Skull4721/hos-compliance-auditor/actions/workflows/ci.yml)

A rules engine for the FMCSA Hours of Service (HOS) regulations that apply to property-carrying
commercial motor vehicle drivers. Give it a driver's ELD duty-status log and it:

- finds every violation, with the time it started, how far over the limit it went, the rule
  citation and a plain-English explanation
- works out the hours available right now (drive clock, 14-hour window, cycle, time until a
  30-minute break is due, and when a 10-hour reset or 34-hour restart would finish)
- builds the weekly recap table drivers use to plan their hours
- draws each day as a paper-logbook style 24-hour grid, with illegal driving shaded red

> **Disclaimer.** This is an educational tool. It is not legal advice and it is not an ELD. It does
> not replace a certified ELD, a carrier's safety department or the regulations themselves.
> Always check 49 CFR Part 395 and FMCSA guidance.

![Result page for the 11-hour violation sample](docs/result-summary.png)

## Why I built this

I drive a truck. Every driver lives by the 11-hour, 14-hour, 30-minute break and 70-hour rules, and the
sleeper berth split is the one rule nearly everyone gets wrong. An ELD shows clocks but rarely explains
*why* a clock is where it is. Fleet safety teams audit logs after the fact and need the exact minute and
rule for each violation. This project turns that domain knowledge into a tested rules engine.

## Screenshots

| Logbook grid with an 11-hour violation | Split sleeper done wrong (7 + 2 = 9 hours) |
| --- | --- |
| ![Grid](docs/grid-violation.png) | ![Split wrong](docs/split-wrong-grids.png) |

![Home page with samples and the upload form](docs/home.png)

## Rules implemented

Sources: 49 CFR 395.1, 395.2, 395.3 and 395.8 as amended by the 2020 HOS final rule (85 FR 33396,
effective Sept. 29, 2020), FMCSA's "Summary of Hours of Service Regulations" page, FMCSA HOS FAQ 4
(Nov. 19, 2020) on split-sleeper pairing, and FMCSA's published HOS examples (2022-04-28). Every rule in
the code carries its citation (`src/hos_auditor/rules.py`).

| Rule | What the engine checks | Citation |
| --- | --- | --- |
| 10 hours off | 10+ consecutive hours of off duty and/or sleeper berth starts a new duty period | 395.3(a)(1) |
| 14-hour window | No driving after the 14th hour from coming on duty. Off-duty time inside the window does not stop it; paired split-sleeper periods are left out | 395.3(a)(2) |
| 11-hour driving | No more than 11 hours of driving in the window | 395.3(a)(3)(i) |
| 30-minute break | No driving once 8 cumulative hours of driving pass without a 30 consecutive minute interruption. Off duty, sleeper berth, on duty not driving, or a consecutive mix all count | 395.3(a)(3)(ii) |
| 60/7 and 70/8 | No driving after 60 or 70 on-duty hours in 7 or 8 consecutive days | 395.3(b) |
| 34-hour restart | 34+ consecutive hours off duty (sleeper counts) starts a new 7/8-day period | 395.3(c) |
| Sleeper berth split | 7/3, 8/2 and similar: two periods of 2+ hours each, totalling 10+, one including 7+ consecutive hours in the sleeper. The clocks are recalculated from the end of the first period and neither period counts against the 14-hour window | 395.1(g)(1)(ii) |
| Adverse driving conditions | Up to 2 more hours of driving and 2 more hours of window when a driving record is flagged `adverse` | 395.1(b)(1) |
| 150 air-mile short haul | Log-level flag. A short-haul driver released within 14 hours is excepted from the 30-minute break. A day longer than 14 hours loses the exception and is reported | 395.1(e)(1), 395.3(a)(3)(ii) |

Only **driving** can break these rules. On-duty work after a limit (unloading, paperwork) is legal,
because the regulation says "may not drive", and the engine treats it that way.

Each violation gets an FMCSA FAQ 4 severity tier: *nominal* (under 15 minutes), *violation*, or
*egregious* (more than 3 hours).

## Architecture

```mermaid
flowchart LR
    A[JSON / CSV log<br/>upload, paste or sample] --> B[parsing.py<br/>validate: contiguity, gaps,<br/>overlaps, time zones, DST]
    B -->|DutyLog| C[engine.py<br/>pure rules engine]
    C --> C1[1-minute UTC timeline]
    C1 --> C2[rest runs and<br/>10-hour resets]
    C2 --> C3[split-sleeper pairing<br/>and calculation periods]
    C3 --> C4[11 / 14 / 30-min /<br/>60-70 checks per minute]
    C4 -->|AnalysisResult| D[report.py<br/>JSON-ready dict]
    C4 --> E[svg.py<br/>24-hour log grids]
    D --> F[FastAPI + Jinja UI]
    E --> F
    D --> G[JSON API /api/analyze]
    D --> H[CLI python -m hos_auditor]
```

- `parsing.py` and `engine.py` do no I/O. The web app, the API and the CLI are thin layers on top.
- `samples.py` builds every sample from a readable list of `(status, hours)` steps, and
  `scripts/generate_samples.py` writes them to `samples/`. CI fails if the files drift.

### How the engine works

1. **One-minute timeline in UTC.** Every duration is counted in elapsed minutes, so a driving stretch
   across midnight or across a daylight saving change is measured in real time. Local time is used only
   to decide which carrier day a minute belongs to.
2. **Rest runs.** Maximal stretches of OFF/SB are found. A run of 10+ hours is a reset and ends a duty
   period.
3. **Split-sleeper pairing.** Inside a duty period, rest runs of 2+ hours are candidates. When a run
   ends, the engine looks back for an earlier candidate it validly pairs with. Each pair sets a new
   *calculation point* at the end of its first period. Each calculation period runs from its calculation
   point to the start of the next pair's second period, with every paired rest left out of the window.
   This is the method in FMCSA's split-sleeper examples.
4. **Minute-by-minute checks.** Each driving minute is tested against every calculation period that
   covers it, the 30-minute break counter and the rolling 7/8-day on-duty total. Violating minutes are
   then grouped per rule and duty period.

## Input format

JSON (times may carry a UTC offset; times without one are read in the home-terminal zone):

```json
{
  "driver": "Sample Driver",
  "home_terminal_tz": "America/Denver",
  "cycle": "70/8",
  "short_haul": false,
  "day_start_hour": 0,
  "events": [
    {"status": "OFF", "start": "2026-04-05T18:00-06:00", "end": "2026-04-06T06:00-06:00"},
    {"status": "ON",  "start": "2026-04-06T06:00-06:00", "end": "2026-04-06T06:30-06:00", "note": "Pre-trip"},
    {"status": "D",   "start": "2026-04-06T06:30-06:00", "end": "2026-04-06T11:30-06:00", "adverse": false}
  ]
}
```

CSV: a header row `status,start,end,note,adverse`. Time zone, cycle and the short-haul flag come from the
form (or `--tz`, `--cycle`, `--short-haul` on the CLI). `end` may be left out when the next row starts
where this one ends; give `as_of` (JSON) for an open last record.

Status values: `OFF`, `SB`, `D`, `ON` (long names such as `driving` or `sleeper berth` and the paper
log line numbers 1-4 also work).

**Validation.** Every minute between the first and last record must have exactly one status. Gaps,
overlaps, records out of order, zero-length records, unknown statuses, unknown time zones and local times
that fall in the spring-forward gap are rejected, and all problems are listed together. Times that are
ambiguous in the fall-back hour and times with seconds produce warnings.

## Samples

| Sample | Expected result |
| --- | --- |
| `clean_week` | No violations |
| `eleven_hour_violation` | 11-hour limit exceeded by 0:30 |
| `missed_30_min_break` | 30-minute break violation, 1:00 of driving past 8 hours |
| `split_sleeper_correct` | No violations; 8/2 split pairs |
| `split_sleeper_wrong` | 7 + 2 = 9 hours does not pair: 11-hour and 14-hour violations |
| `cycle_70_violation` | 70-hour / 8-day violation on day 8 |
| `restart_34_hour` | An exact 34:00 restart; no violations |
| `adverse_conditions` | 12:30 of driving using the 2-hour extension; no violations |
| `short_haul` | 9 hours of driving with no break on a short-haul day; no violations |

## Run it locally

You need Python 3.12 or newer. There is no login and no database.

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pip install -e .
uvicorn hos_auditor.web.app:app --port 8000
# open http://localhost:8000 and click a sample
```

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pip install -e .
uvicorn hos_auditor.web.app:app --port 8000
```

`tzdata` is a dependency so IANA time zones work on Windows too.

**Command line**

```bash
python -m hos_auditor samples/split_sleeper_wrong.json
python -m hos_auditor samples/eleven_hour_violation.csv --tz America/Denver --json
```

Exit code 0 means compliant, 1 means violations, 2 means the log could not be read.

**API**

`POST /api/analyze` with a JSON or CSV body returns the full result as JSON (422 with a list of
issues if the log is invalid). Interactive docs are at `/api/docs`.

## Tests

```bash
pytest --cov
ruff check . && ruff format --check .
```

149 tests, 99% line coverage (measured locally with pytest-cov). They include:

- **Boundaries:** 11:00 vs 11:01 of driving, driving to exactly the 14th hour vs one minute past, a break
  of exactly 30 minutes vs 29, 8:00 vs 8:01 without a break, 70:00 vs 70:01 on duty, a restart of
  33:59 vs 34:00, 9:59 off duty vs 10:00, 13:00 vs 13:01 with adverse conditions.
- **Clock edge cases:** driving across midnight, the fall-back night (wall clock says 10.5 hours, real
  time is 11.5) and the spring-forward night, 23- and 25-hour days in the recap, a carrier day that
  starts at 06:00.
- **FMCSA examples rebuilt from the published narratives:** example 14 (the only violation is the
  30-minute break from 18:30 to 19:00 on day 1), example 15 (no valid split; 11-hour violation 06:00-07:00
  on day 2, 14-hour limit reached but not exceeded because the following 10 hours off pairs with the 7-hour
  sleeper), and an example 16 style chain where one sleeper period pairs both backward and forward.
- **Split pairing table:** 8/2, 7/3, 2-then-8, 7/7 pair; 7/2, 6/4, 8 hours off duty without sleeper, and
  6:59 of sleeper do not.
- Parser validation, the web routes (including HTML escaping of notes and upload size limits), the CLI
  exit codes, and every sample's documented result.

## Tech stack

| Area | Tools |
|---|---|
| Language | Python 3.12+ |
| Rules engine | Pure Python with timezone-aware datetimes (tzdata) |
| Web | FastAPI, Uvicorn, Jinja2, SVG log grids |
| Input | JSON and CSV driver logs |
| Quality | pytest + coverage (85% gate), Ruff |
| CI | GitHub Actions |

## Project layout

```text
src/hos_auditor/             Log parsing, HOS rules engine, CLI and web app
samples/                     Example driver logs, clean and with violations
scripts/generate_samples.py  Regenerates the sample files (CI checks they are current)
docs/                        Screenshots
tests/                       pytest suite
```

## What CI checks

Every push and pull request runs [GitHub Actions](.github/workflows/ci.yml):

- **Test**: Lint; Samples are up to date; Test; CLI smoke test

## Design decisions and interpretations

The regulation leaves room for interpretation in a few places. Each choice below is also written in the
code where it is applied (`engine.py` module docstring).

- **What counts as the 7-hour sleeper period.** A rest run qualifies as the long half of a split if it
  *includes* at least 7 consecutive hours in the sleeper berth. Off-duty time right next to it, in the
  same unbroken rest, counts toward the 10-hour total. FMCSA's summary says the long period "includes" 7
  consecutive sleeper hours; a stricter reading would count only the sleeper part.
- **Choosing a pairing.** When a rest period could pair with more than one earlier period, the engine
  picks the pairing with the fewest violation minutes, then the latest first period because it leaves the
  most time going forward. That follows FMCSA FAQ 4 (fewest and least serious violations, then the most
  time available). The choice is made one pair at a time, not by searching every combination.
- **A 10-hour reset can complete a pair**, which removes the earlier sleeper period from the previous
  window. FMCSA's example 15 does this. A reset is never used as the first half of a pair.
- **Unfinished splits.** If the log ends with driving after an unpaired qualifying rest, 11- and 14-hour
  violations that a later rest period could still cure are marked *provisional*. They are shown but do not
  make the log non-compliant. The engine decides this by re-running the analysis with the rest period
  that would complete the split.
- **Adverse conditions** extend the 11- and 14-hour limits by up to 2 hours for a calculation period,
  starting from the first driving minute flagged adverse in it. Minutes driven before conditions were
  encountered are not cured. The 30-minute break and the 60/70 limits are not extended.
- **Cycle days** are 24-hour periods starting at `day_start_hour` in the home-terminal time zone (395.2
  defines 7 and 8 consecutive days from the time the carrier designates). The default is midnight.
- **Log start.** Hours before the first record are unknown. The driver is assumed rested and the cycle is
  assumed to start at zero; the result says so. Upload at least 8 days for an accurate 70-hour total.
- **Rejecting gaps instead of filling them.** An ELD record has no gaps, so a gap usually means a bad
  export. Guessing "off duty" could hide a violation.
- **One-minute resolution.** ELDs record to the minute in practice, and minute counting makes boundary
  cases exact (the 661st minute of driving is the first one over). A 28-day log with a split every day
  analysed in 0.7 seconds on the build machine.

## Limitations

- Property-carrying rules only. Passenger-carrying rules (10/15-hour), Alaska, oilfield, agricultural and
  other exemptions are not modelled.
- The 150 air-mile radius cannot be checked because the log has no locations. The flag is trusted, and
  only the 14-hour release condition is verified.
- Adverse conditions are trusted as flagged. Whether the conditions were truly unforeseeable is a judgment
  call the tool cannot make.
- The "up to 3 hours in the passenger seat" allowance next to a 7-hour sleeper period (team driving) is not
  modelled. Log that time as off duty or sleeper berth.
- Personal conveyance and yard moves are not separate statuses; log them as OFF or ON.
- Pairing is greedy. For unusual logs with many overlapping candidate pairs, a full search could find a
  pairing with fewer violations.
- FMCSA proposed a pilot program in 2025 (docket FMCSA-2025-0193) that would test 6/4 and 5/5 splits for
  participating drivers. It does not change the general rule, and this tool applies the general rule.
- The pre-2014 restart conditions (two 1-5 a.m. periods, once per week) are no longer in effect and are
  not applied.

## Ideas for later

- Import real ELD output files (the FMCSA ELD data transfer CSV format).
- Team driver logs and the passenger-seat allowance.
- A "what if" planner: given the current clocks, show the latest legal time to start a split or a restart.
- Export the grid and recap as a printable PDF for a driver's records.

## License

MIT
