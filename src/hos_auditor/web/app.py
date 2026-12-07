"""FastAPI web UI and JSON API. Thin I/O layer over the pure engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from hos_auditor import __version__
from hos_auditor.engine import analyze
from hos_auditor.models import DutyLog
from hos_auditor.parsing import LogValidationError, parse_csv, parse_json, to_json_dict
from hos_auditor.report import result_to_dict
from hos_auditor.samples import SAMPLES
from hos_auditor.svg import render_all

HERE = Path(__file__).parent
MAX_UPLOAD_BYTES = 1_000_000

app = FastAPI(title="HOS Compliance Auditor", version=__version__, docs_url="/api/docs", redoc_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


@app.middleware("http")
async def security_headers(request: Request, call_next: Any) -> Response:
    response: Response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if not request.url.path.startswith("/api/docs"):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'",
        )
    return response


def parse_any(text: str | bytes, *, tz: str = "", cycle: str = "", short_haul: bool = False) -> DutyLog:
    """Detect JSON vs CSV. Form options override values in a JSON file."""
    raw = text.decode("utf-8-sig") if isinstance(text, bytes) else text
    stripped = raw.lstrip("﻿ \t\r\n")
    if stripped.startswith(("{", "[")):
        return parse_json(
            stripped,
            home_terminal_tz=tz or None,
            cycle=cycle or None,
            short_haul=True if short_haul else None,
        )
    return parse_csv(
        stripped,
        home_terminal_tz=tz or "America/Chicago",
        cycle=cycle or "70/8",
        short_haul=short_haul,
    )


def _render_result(request: Request, log: DutyLog, source: str, status_code: int = 200) -> HTMLResponse:
    result = analyze(log)
    # svg.py escapes every piece of user text it writes, so the markup is safe to embed.
    grids = [Markup(svg) for svg in render_all(result)]  # noqa: S704
    return templates.TemplateResponse(
        request,
        "result.html",
        {
            "data": result_to_dict(result),
            "days": list(zip(result.recap, grids, strict=True)),
            "source": source,
            "driver": log.driver,
            "log_json": json.dumps(to_json_dict(log), indent=2),
        },
        status_code=status_code,
    )


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "index.html", {"samples": SAMPLES.values(), "issues": [], "form": {}})


@app.get("/sample/{key}", response_class=HTMLResponse)
def show_sample(request: Request, key: str) -> HTMLResponse:
    sample = SAMPLES.get(key)
    if sample is None:
        raise HTTPException(status_code=404, detail="unknown sample")
    log = parse_json(json.dumps(sample.as_dict()))
    return _render_result(request, log, f"Sample: {sample.title}")


@app.post("/analyze", response_class=HTMLResponse)
async def analyze_form(
    request: Request,
    log_text: Annotated[str, Form()] = "",
    tz: Annotated[str, Form()] = "",
    cycle: Annotated[str, Form()] = "",
    short_haul: Annotated[bool, Form()] = False,
    upload: Annotated[UploadFile | None, File()] = None,
) -> HTMLResponse:
    content: bytes | str = log_text
    source = "Pasted log"
    if upload is not None and upload.filename:
        content = await upload.read(MAX_UPLOAD_BYTES + 1)
        source = f"Uploaded file: {upload.filename}"
        if len(content) > MAX_UPLOAD_BYTES:
            return _form_error(request, ["the file is larger than 1 MB"], log_text, tz, cycle, short_haul)
    if not content or not str(content).strip():
        return _form_error(request, ["paste a log, upload a file or pick a sample"], log_text, tz, cycle, short_haul)
    try:
        log = parse_any(content, tz=tz.strip(), cycle=cycle.strip(), short_haul=short_haul)
    except LogValidationError as exc:
        return _form_error(request, exc.issues, log_text, tz, cycle, short_haul)
    return _render_result(request, log, source)


def _form_error(request: Request, issues: list[str], text: str, tz: str, cycle: str, short_haul: bool) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "samples": SAMPLES.values(),
            "issues": issues,
            "form": {"log_text": text, "tz": tz, "cycle": cycle, "short_haul": short_haul},
        },
        status_code=422,
    )


@app.get("/api/samples")
def api_samples() -> list[dict[str, str]]:
    return [
        {"key": s.key, "title": s.title, "description": s.description, "expect": s.expect} for s in SAMPLES.values()
    ]


@app.get("/api/samples/{key}")
def api_sample(key: str) -> dict[str, Any]:
    sample = SAMPLES.get(key)
    if sample is None:
        raise HTTPException(status_code=404, detail="unknown sample")
    return sample.as_dict()


@app.post("/api/analyze")
async def api_analyze(request: Request) -> JSONResponse:
    body = await request.body()
    if len(body) > MAX_UPLOAD_BYTES:
        return JSONResponse({"issues": ["request body is larger than 1 MB"]}, status_code=413)
    try:
        log = parse_any(body)
    except LogValidationError as exc:
        return JSONResponse({"issues": exc.issues}, status_code=422)
    return JSONResponse(result_to_dict(analyze(log)))


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
