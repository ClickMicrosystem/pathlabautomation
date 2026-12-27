from __future__ import annotations

import csv
import hmac
import logging
import io
import os
import secrets
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from accountability_service import database

logger = logging.getLogger("accountability_service")

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))
RETENTION_INTERVAL_SECONDS = 24 * 60 * 60
_retention_stop = threading.Event()
app = FastAPI(title="PathLab Accountability Service", version="1.0.0")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("ACCOUNTABILITY_SESSION_SECRET", "UNCONFIGURED_SECRET"),
    same_site="strict",
    https_only=True,
)


class EnrollmentRequest(BaseModel):
    host_id: str = Field(min_length=8, max_length=128)
    host_name: str = Field(min_length=1, max_length=255)
    client_name: str = Field(min_length=1, max_length=255)
    license_status: str = Field(default="unknown", max_length=32)
    license_reference: str = Field(default="", max_length=128)


class UsageEvent(BaseModel):
    event_id: str = Field(min_length=16, max_length=128)
    host_id: str = Field(min_length=8, max_length=128)
    analyzer_id: str = Field(min_length=1, max_length=128)
    analyzer_name: str = Field(default="", max_length=255)
    order_reference: str = Field(min_length=32, max_length=128)
    event_time: datetime
    result_count: int = Field(default=1, ge=1, le=1)


class AnalyzerRecord(BaseModel):
    analyzer_id: str = Field(min_length=1, max_length=128)
    analyzer_name: str = Field(min_length=1, max_length=255)
    connection_id: Optional[int] = None
    connection_type: Optional[str] = None
    listener_port: Optional[int] = None
    expected_sender_name: Optional[str] = None
    com_port: Optional[str] = None
    baud_rate: Optional[int] = None
    configured_ip: Optional[str] = None
    observed_local_ip: Optional[str] = None
    observed_local_port: Optional[int] = None
    observed_remote_ip: Optional[str] = None
    observed_remote_port: Optional[int] = None
    status: str = Field(default="Inactive", max_length=16)
    last_activity_at: Optional[str] = None
    last_communication_result: Optional[str] = Field(default=None, max_length=255)


class ConnectionEvent(BaseModel):
    event_id: str = Field(min_length=16, max_length=128)
    analyzer_id: str = Field(min_length=1, max_length=128)
    connection_id: int
    event_type: str = Field(min_length=1, max_length=64)
    local_ip: Optional[str] = None
    local_port: Optional[int] = None
    remote_ip: Optional[str] = None
    remote_port: Optional[int] = None
    detail: Optional[str] = Field(default=None, max_length=255)
    event_time: datetime


class SyncHost(BaseModel):
    host_id: str = Field(min_length=8, max_length=128)
    host_name: str = Field(min_length=1, max_length=255)
    client_name: str = Field(min_length=1, max_length=255)
    license_status: str = Field(default="unknown", max_length=32)
    license_reference: str = Field(default="", max_length=128)


class SyncRequest(BaseModel):
    host: SyncHost
    analyzers: list[AnalyzerRecord] = Field(default_factory=list, max_length=500)
    events: list[UsageEvent] = Field(default_factory=list, max_length=500)
    connection_events: list[ConnectionEvent] = Field(default_factory=list, max_length=500)


def _admin_credentials() -> tuple[str, str, str]:
    username = os.getenv("ACCOUNTABILITY_ADMIN_USERNAME", "").strip()
    password = os.getenv("ACCOUNTABILITY_ADMIN_PASSWORD", "")
    session_secret = os.getenv("ACCOUNTABILITY_SESSION_SECRET", "")
    enrollment_secret = os.getenv("ACCOUNTABILITY_ENROLLMENT_TOKEN", "")
    if (
        not username
        or not password
        or len(session_secret) < 32
        or len(enrollment_secret) < 32
    ):
        raise RuntimeError(
            "ACCOUNTABILITY_ADMIN_USERNAME, ACCOUNTABILITY_ADMIN_PASSWORD, and "
            "32-character ACCOUNTABILITY_SESSION_SECRET and "
            "ACCOUNTABILITY_ENROLLMENT_TOKEN values are required"
        )
    return username, password, session_secret


def _retention_worker() -> None:
    while not _retention_stop.wait(RETENTION_INTERVAL_SECONDS):
        try:
            database.run_retention()
        except Exception:
            logger.exception("Accountability retention run failed")


def _admin_user(request: Request) -> Optional[str]:
    username = request.session.get("accountability_admin")
    return username if isinstance(username, str) else None


def _ensure_csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return token


def _verify_csrf(request: Request, submitted_token: str) -> None:
    expected_token = request.session.get("csrf_token")
    if not isinstance(expected_token, str) or not hmac.compare_digest(
        expected_token, submitted_token
    ):
        raise HTTPException(status_code=403, detail="Invalid form token")


def _require_admin(request: Request) -> str:
    username = _admin_user(request)
    if username is None:
        raise HTTPException(status_code=401, detail="Admin authentication required")
    return username


def _report_range(period: str) -> tuple[date, date]:
    today = datetime.now(timezone.utc).date()
    if period == "daily":
        return today, today
    if period == "weekly":
        return today - timedelta(days=6), today
    if period == "monthly":
        return today.replace(day=1), today
    raise HTTPException(status_code=400, detail="Period must be daily, weekly, or monthly")


@app.on_event("startup")
async def startup() -> None:
    _admin_credentials()
    database.init_db()
    database.run_retention()
    if not hasattr(app.state, "retention_thread") or not app.state.retention_thread.is_alive():
        _retention_stop.clear()
        app.state.retention_thread = threading.Thread(
            target=_retention_worker,
            daemon=True,
            name="AccountabilityRetention",
        )
        app.state.retention_thread.start()


@app.on_event("shutdown")
async def shutdown() -> None:
    _retention_stop.set()
    thread = getattr(app.state, "retention_thread", None)
    if thread is not None:
        thread.join(timeout=1)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/v1/enroll")
async def enroll(
    payload: EnrollmentRequest,
    x_enrollment_token: str = Header(default=""),
) -> dict[str, str]:
    expected_token = os.getenv("ACCOUNTABILITY_ENROLLMENT_TOKEN", "")
    if not expected_token or not hmac.compare_digest(x_enrollment_token, expected_token):
        database.audit("unknown", "enrollment_rejected_invalid_token", payload.host_id)
        raise HTTPException(status_code=401, detail="Invalid enrollment credentials")
    if database.host_exists(payload.host_id):
        database.audit("system", "enrollment_rejected_already_registered", payload.host_id)
        raise HTTPException(
            status_code=409,
            detail="Host is already enrolled; contact the service provider for re-enrollment",
        )

    host_token = secrets.token_urlsafe(32)
    status = database.enroll_host(
        payload.host_id,
        payload.host_name,
        payload.client_name,
        host_token,
        payload.license_reference,
        payload.license_status,
    )
    database.audit("system", "host_enrolled", payload.host_id)
    return {
        "host_id": payload.host_id,
        "host_token": host_token,
        "status": status,
    }


@app.post("/api/v1/sync")
async def sync(
    payload: SyncRequest,
    x_host_id: str = Header(default=""),
    x_host_token: str = Header(default=""),
) -> dict[str, list[str]]:
    if not x_host_id or payload.host.host_id != x_host_id:
        database.audit(x_host_id or "unknown", "sync_rejected_identity_mismatch")
        raise HTTPException(status_code=401, detail="Host identity mismatch")
    host = database.authenticate_host(x_host_id, x_host_token)
    if host is None:
        database.audit(x_host_id, "sync_rejected_invalid_credentials")
        raise HTTPException(status_code=401, detail="Invalid host credentials")
    if host["status"] != "approved":
        database.audit(x_host_id, f"sync_rejected_{host['status']}")
        raise HTTPException(status_code=403, detail=f"Host enrollment is {host['status']}")
    if any(event.host_id != x_host_id for event in payload.events):
        database.audit(x_host_id, "sync_rejected_event_identity_mismatch")
        raise HTTPException(status_code=400, detail="Event host identity mismatch")

    accepted, accepted_connections = database.save_sync(
        payload.host.model_dump(mode="json"),
        [item.model_dump(mode="json") for item in payload.analyzers],
        [item.model_dump(mode="json") for item in payload.events],
        [item.model_dump(mode="json") for item in payload.connection_events],
    )
    database.audit(
        x_host_id,
        "sync_accepted",
        f"events={len(accepted)};connections={len(accepted_connections)}",
    )
    database.run_retention()
    return {
        "accepted_event_ids": accepted,
        "accepted_connection_event_ids": accepted_connections,
    }


@app.get("/", response_class=HTMLResponse)
async def root(request: Request) -> Response:
    if _admin_user(request):
        return RedirectResponse("/admin/hosts", status_code=303)
    return RedirectResponse("/admin/login", status_code=303)


@app.get("/admin/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "error": request.query_params.get("error"),
            "csrf_token": _ensure_csrf_token(request),
        },
    )


@app.post("/admin/login")
async def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(...),
) -> Response:
    _verify_csrf(request, csrf_token)
    expected_username, expected_password, _ = _admin_credentials()
    if not (
        hmac.compare_digest(username, expected_username)
        and hmac.compare_digest(password, expected_password)
    ):
        database.audit(username[:255], "login_failed")
        return RedirectResponse("/admin/login?error=Invalid+credentials", status_code=303)
    request.session.clear()
    request.session["accountability_admin"] = expected_username
    request.session["csrf_token"] = secrets.token_urlsafe(32)
    database.audit(expected_username, "login_success")
    return RedirectResponse("/admin/hosts", status_code=303)


@app.post("/admin/logout")
async def logout(request: Request, csrf_token: str = Form(...)) -> Response:
    _verify_csrf(request, csrf_token)
    request.session.clear()
    return RedirectResponse("/admin/login", status_code=303)


@app.get("/admin/hosts", response_class=HTMLResponse)
async def hosts_page(request: Request) -> HTMLResponse:
    _require_admin(request)
    return TEMPLATES.TemplateResponse(
        request=request,
        name="hosts.html",
        context={
            "hosts": database.list_hosts(),
            "analyzers": database.list_analyzers(),
            "csrf_token": _ensure_csrf_token(request),
        },
    )


@app.post("/admin/hosts/{host_id}/{status}")
async def update_host(
    host_id: str,
    status: str,
    request: Request,
    csrf_token: str = Form(...),
) -> Response:
    _verify_csrf(request, csrf_token)
    actor = _require_admin(request)
    if status not in ("approved", "blocked"):
        raise HTTPException(status_code=400, detail="Unsupported host status")
    database.set_host_status(host_id, status)
    database.audit(actor, f"host_{status}", host_id)
    return RedirectResponse("/admin/hosts", status_code=303)


@app.get("/admin/reports", response_class=HTMLResponse)
async def reports_page(
    request: Request,
    period: str = "monthly",
    host_id: Optional[str] = None,
    analyzer_id: Optional[str] = None,
) -> HTMLResponse:
    actor = _require_admin(request)
    start_date, end_date = _report_range(period)
    database.audit(actor, "report_view", f"{period}:{host_id or ''}:{analyzer_id or ''}")
    return TEMPLATES.TemplateResponse(
        request=request,
        name="reports.html",
        context={
            "period": period,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "rows": database.report_counts(
                start_date.isoformat(), end_date.isoformat(), host_id, analyzer_id
            ),
            "events": (
                database.list_usage_events(
                    start_date.isoformat(), end_date.isoformat(), host_id, analyzer_id
                )
                if host_id or analyzer_id else []
            ),
            "selected_host_id": host_id,
            "selected_analyzer_id": analyzer_id,
            "audits": database.list_recent_audits(),
            "aggregates": database.list_monthly_aggregates(),
            "csrf_token": _ensure_csrf_token(request),
        },
    )


@app.get("/admin/reports.csv")
async def export_reports(request: Request, period: str = "monthly") -> Response:
    actor = _require_admin(request)
    start_date, end_date = _report_range(period)
    rows = database.report_counts(start_date.isoformat(), end_date.isoformat())
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=[
            "host_name", "client_name", "license_reference", "license_status",
            "last_sync_at", "analyzer_name", "host_id", "analyzer_id",
            "test_count", "delayed_count",
        ],
    )
    writer.writeheader()
    writer.writerows(rows)
    database.audit(actor, "report_export", f"{period}:{start_date}:{end_date}")
    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=accountability-report.csv"},
    )
