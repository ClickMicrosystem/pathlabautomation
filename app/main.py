"""FastAPI application entry point for the HORIBA Yumizen H500/H500E
ASTM decoder service."""
from __future__ import annotations

from pathlib import Path

import os

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
import threading
import time

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.utils.logger import get_logger

_logger = get_logger(__name__)
_DEFAULT_SESSION_SECRET = "dummy-login-secret-key"
SESSION_SECRET_KEY = os.environ.get("SESSION_SECRET_KEY", _DEFAULT_SESSION_SECRET)
if SESSION_SECRET_KEY == _DEFAULT_SESSION_SECRET:
    _logger.warning(
        "SESSION_SECRET_KEY is not set; using an insecure default. "
        "Set SESSION_SECRET_KEY in the environment before deploying to production."
    )

from app.routers import decode
from app.routers import results
from app.routers import ui
from app.routers import piysan
from app.services.connection_manager import ConnectionManager
from app.services.database import init_databases, mark_connections_inactive_after_restart

app = FastAPI(
    title="HORIBA Yumizen H500/H500E ASTM Decoder",
    description=(
        "Decodes raw ASTM host-connection captures from HORIBA Yumizen "
        "H500/H500E hematology analyzers (per the RAA085BEN spec) into "
        "structured patient, order, result, comment, histogram and matrix data."
    ),
    version="1.0.0",
)

app.include_router(decode.router)
app.include_router(results.router)
app.include_router(ui.router)
app.include_router(piysan.router)

SESSION_IDLE_TIMEOUT_SECONDS = 60 * 60  # auto-logout after 1 hour of inactivity


class IdleSessionTimeoutMiddleware(BaseHTTPMiddleware):
    """Clears the session (forcing a re-login) once it has been idle past the timeout."""

    async def dispatch(self, request: Request, call_next):
        session = request.session
        if session.get("authenticated"):
            now = time.time()
            last_activity = session.get("last_activity")
            if last_activity is not None and (now - last_activity) > SESSION_IDLE_TIMEOUT_SECONDS:
                session.clear()
            else:
                session["last_activity"] = now
        return await call_next(request)


# NOTE: order matters - the middleware added LAST runs FIRST on the way in, so
# SessionMiddleware (which decodes the session cookie into request.session) must
# be added after IdleSessionTimeoutMiddleware so the session is already populated
# by the time our idle check runs.
app.add_middleware(IdleSessionTimeoutMiddleware)
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET_KEY, same_site="lax")
connection_manager = ConnectionManager()
_watchdog_stop = threading.Event()
_accountability_sync_stop = threading.Event()
_piysan_retry_stop = threading.Event()
PIYSAN_RETRY_INTERVAL_SECONDS = 30


def _listener_watchdog() -> None:
    while not _watchdog_stop.is_set():
        time.sleep(10)
        connection_manager.ensure_all_running()


def _piysan_retry_worker() -> None:
    from app.services.piysan_service import process_due_submission_retries

    while not _piysan_retry_stop.is_set():
        try:
            process_due_submission_retries()
        except Exception:
            _logger.exception("Piysan retry worker failed")
        if _piysan_retry_stop.wait(PIYSAN_RETRY_INTERVAL_SECONDS):
            return


@app.on_event("startup")
async def startup_event() -> None:
    from app.services.license import ensure_licensed

    ensure_licensed()
    init_databases()
    mark_connections_inactive_after_restart()
    connection_manager.sync_from_db()
    app.state.connection_manager = connection_manager
    if not hasattr(app.state, "watchdog_thread") or not app.state.watchdog_thread.is_alive():
        _watchdog_stop.clear()
        app.state.watchdog_thread = threading.Thread(target=_listener_watchdog, daemon=True, name="ListenerWatchdog")
        app.state.watchdog_thread.start()
    from app.services.accountability_client import is_sync_configured, sync_worker

    if is_sync_configured() and (
        not hasattr(app.state, "accountability_sync_thread")
        or not app.state.accountability_sync_thread.is_alive()
    ):
        _accountability_sync_stop.clear()
        app.state.accountability_sync_thread = threading.Thread(
            target=sync_worker,
            args=(_accountability_sync_stop,),
            daemon=True,
            name="AccountabilitySync",
        )
        app.state.accountability_sync_thread.start()
    if not hasattr(app.state, "piysan_retry_thread") or not app.state.piysan_retry_thread.is_alive():
        _piysan_retry_stop.clear()
        app.state.piysan_retry_thread = threading.Thread(
            target=_piysan_retry_worker,
            daemon=True,
            name="PiysanSubmissionRetry",
        )
        app.state.piysan_retry_thread.start()


@app.on_event("shutdown")
async def shutdown_event() -> None:
    _watchdog_stop.set()
    _accountability_sync_stop.set()
    _piysan_retry_stop.set()
    connection_manager.stop_all()
    sync_thread = getattr(app.state, "accountability_sync_thread", None)
    if sync_thread is not None:
        sync_thread.join(timeout=1)
    retry_thread = getattr(app.state, "piysan_retry_thread", None)
    if retry_thread is not None:
        retry_thread.join(timeout=1)


@app.get("/health", tags=["meta"])
async def health() -> JSONResponse:
    statuses = connection_manager.status()
    return JSONResponse({
        "status": "ok",
        "connections": statuses,
        "listener_running": any(s["running"] for s in statuses),
    })
