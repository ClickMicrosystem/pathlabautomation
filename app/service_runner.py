"""Windows service entrypoint for the lab decoder application."""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

from app.main import app
from app.utils.logger import get_logger

logger = get_logger(__name__)
LICENSE_RECHECK_INTERVAL_SECONDS = 24 * 60 * 60


def _base_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def create_server() -> uvicorn.Server:
    host = os.getenv("LAB_APP_HOST", "0.0.0.0")
    port = int(os.getenv("LAB_APP_PORT", "8000"))
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    return uvicorn.Server(config)


def run_server(server: uvicorn.Server) -> None:
    try:
        server.run()
    except SystemExit as exc:
        # Uvicorn raises SystemExit (not Exception) when FastAPI's startup
        # fails - and Python's threading module silently discards SystemExit
        # from a background thread, so without this the failure leaves no trace
        # at all. The real cause was already logged by uvicorn just above this.
        logger.error("uvicorn exited during startup (code=%s) - see the traceback logged just above for the real cause", exc.code)
        return
    except Exception:
        logger.exception("uvicorn.run() raised - server thread exiting")
        raise
    if server.should_exit:
        logger.info("Uvicorn server stopped after a shutdown request.")
    else:
        logger.error(
            "Uvicorn server returned without a shutdown request. The service will stop; "
            "check the log lines above for the cause."
        )


def monitor_license(
    server: uvicorn.Server,
    stop_event: threading.Event,
    interval_seconds: int = LICENSE_RECHECK_INTERVAL_SECONDS,
    license_check=None,
) -> None:
    from app.services.license import LicenseError, ensure_licensed

    check_license = license_check or ensure_licensed
    while not stop_event.wait(interval_seconds):
        try:
            check_license()
        except LicenseError as exc:
            logger.error("Daily license check failed - stopping service: %s", exc)
            server.should_exit = True
            stop_event.set()
            return
        except Exception:
            logger.exception("Unexpected license check error - stopping service")
            server.should_exit = True
            stop_event.set()
            return


def open_browser() -> None:
    url = os.getenv("LAB_APP_URL", "http://127.0.0.1:8000")
    time.sleep(2)
    try:
        import webbrowser

        webbrowser.open(url)
    except Exception:
        pass


def main(shutdown_event: threading.Event | None = None) -> None:
    from app.services.license import LicenseError, ensure_licensed

    try:
        ensure_licensed()
    except LicenseError as exc:
        logger.error("License check failed - service will not start: %s", exc)
        raise

    server = create_server()
    stop_event = threading.Event()
    license_thread = threading.Thread(
        target=monitor_license,
        args=(server, stop_event),
        daemon=True,
        name="LicenseMonitor",
    )
    license_thread.start()
    server_thread = threading.Thread(target=run_server, args=(server,), daemon=True)
    server_thread.start()
    open_browser()
    while server_thread.is_alive():
        server_thread.join(timeout=0.25)
        if shutdown_event is not None and shutdown_event.is_set():
            server.should_exit = True
    stop_event.set()
    license_thread.join(timeout=1)
    if shutdown_event is not None and shutdown_event.is_set():
        logger.info("Service stop requested; server thread has stopped.")
    else:
        logger.error("Server thread ended unexpectedly; service will report as stopped.")


if __name__ == "__main__":
    main()
