from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from hos_auditor.samples import SAMPLES
from hos_auditor.web.app import app


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


CSV = (
    "status,start,end,note,adverse\n"
    "OFF,2026-04-05T18:00,2026-04-06T06:00,,\n"
    "D,2026-04-06T06:00,2026-04-06T15:00,No break,\n"
    "OFF,2026-04-06T15:00,2026-04-07T06:00,,\n"
)


def test_index(client: TestClient):
    r = client.get("/")
    assert r.status_code == 200
    assert "Not legal advice" in r.text
    for s in SAMPLES.values():
        assert f"/sample/{s.key}" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]


@pytest.mark.parametrize("key", list(SAMPLES))
def test_every_sample_page_renders(client: TestClient, key: str):
    r = client.get(f"/sample/{key}")
    assert r.status_code == 200
    assert "<svg" in r.text
    assert "Available now" in r.text


def test_violation_sample_page(client: TestClient):
    r = client.get("/sample/eleven_hour_violation")
    assert "1 violation found" in r.text
    assert "49 CFR 395.3(a)(3)(i)" in r.text


def test_unknown_sample(client: TestClient):
    assert client.get("/sample/nope").status_code == 404
    assert client.get("/api/samples/nope").status_code == 404


def test_paste_csv(client: TestClient):
    r = client.post("/analyze", data={"log_text": CSV, "tz": "America/Denver"})
    assert r.status_code == 200
    assert "30-minute break" in r.text


def test_upload_json(client: TestClient):
    body = json.dumps(SAMPLES["split_sleeper_correct"].as_dict()).encode()
    r = client.post("/analyze", files={"upload": ("week.json", body, "application/json")})
    assert r.status_code == 200
    assert "No violations found" in r.text
    assert "Uploaded file: week.json" in r.text


def test_upload_too_large(client: TestClient):
    r = client.post("/analyze", files={"upload": ("big.json", b" " * 1_000_001, "application/json")})
    assert r.status_code == 422
    assert "larger than 1 MB" in r.text


def test_form_validation_errors_are_shown(client: TestClient):
    bad = CSV.replace("2026-04-06T06:00,2026-04-06T15:00", "2026-04-06T06:30,2026-04-06T15:00")
    r = client.post("/analyze", data={"log_text": bad})
    assert r.status_code == 422
    assert "gap of 0h 30m" in r.text


def test_empty_form(client: TestClient):
    assert client.post("/analyze", data={"log_text": "  "}).status_code == 422


def test_form_overrides_cycle_and_short_haul(client: TestClient):
    r = client.post("/analyze", data={"log_text": CSV, "tz": "America/Denver", "cycle": "60/7", "short_haul": "true"})
    assert r.status_code == 200
    assert "No violations found" in r.text  # short-haul: no 30-minute break needed
    assert "Cycle 60/7" in r.text


def test_note_text_is_escaped(client: TestClient):
    evil = CSV.replace("No break", "<script>alert(1)</script>")
    r = client.post("/analyze", data={"log_text": evil, "tz": "America/Denver"})
    assert "<script>alert(1)</script>" not in r.text


def test_api(client: TestClient):
    assert len(client.get("/api/samples").json()) == len(SAMPLES)
    sample = client.get("/api/samples/missed_30_min_break").json()
    r = client.post("/api/analyze", content=json.dumps(sample))
    assert r.status_code == 200
    assert r.json()["violations"][0]["rule_id"] == "30_MIN_BREAK"
    bad = client.post("/api/analyze", content=b'{"events": []}')
    assert bad.status_code == 422
    assert bad.json()["issues"]
    assert client.post("/api/analyze", content=b"x" * 1_000_001).status_code == 413


def test_healthz(client: TestClient):
    assert client.get("/healthz").json()["status"] == "ok"
