import threading
import time

from app import service_runner
from app.service_runner import monitor_license
from app.services.license import LicenseError


class _FakeServer:
    should_exit = False


def test_daily_license_failure_stops_server():
    server = _FakeServer()
    stop_event = threading.Event()

    def reject_license():
        raise LicenseError("expired")

    monitor_license(server, stop_event, interval_seconds=0, license_check=reject_license)

    assert server.should_exit is True
    assert stop_event.is_set()


def test_main_stops_server_when_shutdown_is_requested(monkeypatch):
    class _RunningServer:
        def __init__(self):
            self.should_exit = False
            self.started = threading.Event()

        def run(self):
            self.started.set()
            while not self.should_exit:
                time.sleep(0.01)

    server = _RunningServer()
    shutdown_event = threading.Event()
    monkeypatch.setattr("app.services.license.ensure_licensed", lambda: None)
    monkeypatch.setattr(service_runner, "create_server", lambda: server)
    monkeypatch.setattr(service_runner, "open_browser", lambda: None)

    main_thread = threading.Thread(
        target=service_runner.main,
        args=(shutdown_event,),
        daemon=True,
    )
    main_thread.start()
    assert server.started.wait(timeout=1)

    shutdown_event.set()
    main_thread.join(timeout=2)

    assert not main_thread.is_alive()
    assert server.should_exit is True
