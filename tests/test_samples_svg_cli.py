from __future__ import annotations

import json
from pathlib import Path

import pytest

from hos_auditor.cli import main
from hos_auditor.engine import analyze
from hos_auditor.parsing import parse_json
from hos_auditor.report import hhmm, result_to_dict
from hos_auditor.rules import RULE_11, RULE_14, RULE_BREAK, RULE_CYCLE_70
from hos_auditor.samples import SAMPLES
from hos_auditor.svg import render_all

ROOT = Path(__file__).resolve().parent.parent

EXPECTED = {
    "clean_week": set(),
    "eleven_hour_violation": {RULE_11.id},
    "missed_30_min_break": {RULE_BREAK.id},
    "split_sleeper_correct": set(),
    "split_sleeper_wrong": {RULE_11.id, RULE_14.id},
    "cycle_70_violation": {RULE_CYCLE_70.id},
    "restart_34_hour": set(),
    "adverse_conditions": set(),
    "short_haul": set(),
}


def analyzed(key: str):
    return analyze(parse_json(json.dumps(SAMPLES[key].as_dict())))


@pytest.mark.parametrize("key", list(SAMPLES))
def test_each_sample_gives_its_documented_result(key: str):
    result = analyzed(key)
    assert {v.rule_id for v in result.violations} == EXPECTED[key]
    assert result.compliant is (not EXPECTED[key])


def test_sample_specifics():
    assert analyzed("eleven_hour_violation").violations[0].minutes_over == 30
    assert analyzed("missed_30_min_break").violations[0].minutes_over == 60
    assert len(analyzed("split_sleeper_correct").splits) >= 1
    assert any(d.restart_completed for d in analyzed("restart_34_hour").recap)
    assert any(n.kind == "adverse" for n in analyzed("adverse_conditions").notices)


@pytest.mark.parametrize("key", list(SAMPLES))
def test_committed_sample_files_match_the_builders(key: str):
    on_disk = json.loads((ROOT / "samples" / f"{key}.json").read_text(encoding="utf-8"))
    assert on_disk == SAMPLES[key].as_dict(), "run scripts/generate_samples.py"


def test_svg_grid_marks_violations():
    result = analyzed("eleven_hour_violation")
    svgs = render_all(result)
    assert len(svgs) == len(result.recap)
    joined = "".join(svgs)
    assert joined.count("<svg") == len(svgs)
    for label in ("1. Off Duty", "2. Sleeper Berth", "3. Driving", "4. On Duty (ND)"):
        assert label in svgs[0]
    assert 'class="g-viol"' in joined
    assert "Violations: 11-hr" in joined


def test_svg_clean_week_has_no_violation_marks():
    assert 'class="g-viol"' not in "".join(render_all(analyzed("clean_week")))


def test_svg_dst_day_is_wider_and_labeled():
    events = [{"status": "OFF", "start": "2026-10-31T12:00", "end": "2026-11-02T00:00"}]
    result = analyze(parse_json(json.dumps({"home_terminal_tz": "America/Denver", "events": events})))
    svgs = render_all(result)
    assert "daylight saving change" in svgs[1]
    assert 'width="815"' in svgs[1] or "25:00" in svgs[1]


def test_report_dict_shape():
    data = result_to_dict(analyzed("cycle_70_violation"))
    assert data["compliant"] is False
    assert data["violations"][0]["over"] == "3:00"
    assert data["available"]["cycle_left"] == "0:00"
    assert hhmm(None) == "n/a"
    assert hhmm(-5) == "-0:05"


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    assert main([str(ROOT / "samples" / "clean_week.json")]) == 0
    assert main([str(ROOT / "samples" / "eleven_hour_violation.json")]) == 1
    out = capsys.readouterr().out
    assert "11-hour driving limit" in out
    assert main([str(ROOT / "samples" / "eleven_hour_violation.csv"), "--tz", "America/Denver", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["violations"][0]["rule_id"] == RULE_11.id
    bad = tmp_path / "bad.json"
    bad.write_text('{"events": []}', encoding="utf-8")
    assert main([str(bad)]) == 2
    assert "could not be analyzed" in capsys.readouterr().err
