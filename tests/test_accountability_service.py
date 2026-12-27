import hashlib
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from accountability_service import database


@pytest.fixture
def accountability_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCOUNTABILITY_DB_PATH", str(tmp_path / "central.sqlite3"))
    monkeypatch.setenv("ACCOUNTABILITY_ADMIN_USERNAME", "admin@example.test")
    monkeypatch.setenv("ACCOUNTABILITY_ADMIN_PASSWORD", "test-password")
    monkeypatch.setenv("ACCOUNTABILITY_SESSION_SECRET", "s" * 48)
    monkeypatch.setenv("ACCOUNTABILITY_ENROLLMENT_TOKEN", "e" * 48)
    from accountability_service.main import app

    with TestClient(app, base_url="https://testserver") as client:
        yield client


def _enroll(client):
    response = client.post(
        "/api/v1/enroll",
        headers={"X-Enrollment-Token": "e" * 48},
        json={
            "host_id": "host-identity-123",
            "host_name": "LAB-HOST-1",
            "client_name": "Test Lab",
            "license_status": "valid",
            "license_reference": "license-reference-hash",
        },
    )
    assert response.status_code == 200
    return response.json()["host_token"]


def test_enrollment_requires_approval_and_sync_deduplicates(
    accountability_client,
):
    token = _enroll(accountability_client)
    enrolled_host = database.list_hosts()[0]
    assert enrolled_host["license_status"] == "valid"
    assert enrolled_host["license_reference"] == "license-reference-hash"
    now = datetime.now(timezone.utc).isoformat()
    event_id = "a" * 64
    event = {
        "event_id": event_id,
        "host_id": "host-identity-123",
        "analyzer_id": "7:connection-2",
        "analyzer_name": "Analyzer A",
        "order_reference": hashlib.sha256(b"order").hexdigest(),
        "event_time": now,
        "result_count": 1,
    }
    payload = {
        "host": {
            "host_id": "host-identity-123",
            "host_name": "LAB-HOST-1",
            "client_name": "Test Lab",
            "license_status": "valid",
        },
        "analyzers": [{
            "analyzer_id": "7:connection-2",
            "analyzer_name": "Analyzer A",
            "connection_type": "network",
            "listener_port": 5201,
            "status": "Active",
        }],
        "events": [event],
        "connection_events": [{
            "event_id": "d" * 64,
            "analyzer_id": "7:connection-2",
            "connection_id": 2,
            "event_type": "connected",
            "event_time": now,
        }],
    }
    headers = {
        "X-Host-ID": "host-identity-123",
        "X-Host-Token": token,
    }

    pending_response = accountability_client.post(
        "/api/v1/sync", headers=headers, json=payload
    )
    assert pending_response.status_code == 403
    assert database.list_recent_audits()[0]["action"] == "sync_rejected_pending"

    database.set_host_status("host-identity-123", "approved")
    first = accountability_client.post("/api/v1/sync", headers=headers, json=payload)
    second = accountability_client.post("/api/v1/sync", headers=headers, json=payload)

    assert first.status_code == 200
    assert second.json()["accepted_event_ids"] == [event_id]
    assert first.json()["accepted_connection_event_ids"] == ["d" * 64]
    assert second.json()["accepted_connection_event_ids"] == ["d" * 64]
    aggregates = database.list_monthly_aggregates()
    assert len(aggregates) == 1
    assert aggregates[0]["test_count"] == 1


def test_admin_login_requires_csrf_token_and_uses_configured_credentials(
    accountability_client,
):
    page = accountability_client.get("/admin/login")
    csrf_token = re.search(
        r'name="csrf_token" value="([^"]+)"', page.text
    ).group(1)
    response = accountability_client.post(
        "/admin/login",
        data={
            "username": "admin@example.test",
            "password": "test-password",
            "csrf_token": csrf_token,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert accountability_client.get("/admin/hosts").status_code == 200


def test_raw_usage_retention_preserves_monthly_archive(accountability_client):
    now = datetime.now(timezone.utc)
    old_event_time = (now - timedelta(days=400)).isoformat()
    host_id = "retention-host-123"
    database.enroll_host(host_id, "LAB-HOST-2", "Test Lab", "random-token")
    database.save_sync(
        {
            "host_id": host_id,
            "host_name": "LAB-HOST-2",
            "client_name": "Test Lab",
            "license_status": "valid",
        },
        [],
        [{
            "event_id": "b" * 64,
            "host_id": host_id,
            "analyzer_id": "connection-1",
            "analyzer_name": "Analyzer B",
            "order_reference": hashlib.sha256(b"old-order").hexdigest(),
            "event_time": old_event_time,
            "result_count": 1,
        }],
        [],
    )

    database.run_retention(now)

    with database._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0] == 0
    assert database.list_monthly_aggregates()[0]["test_count"] == 1


def test_reports_show_delayed_events_and_allow_event_drilldown(accountability_client):
    host_id = "report-host-123"
    database.enroll_host(
        host_id, "REPORT-HOST", "Report Lab", "report-token", "license-ref-123"
    )
    database.set_host_status(host_id, "approved")
    event_time = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    event_id = "c" * 64
    order_hash = hashlib.sha256(b"order-reference").hexdigest()
    database.save_sync(
        {
            "host_id": host_id,
            "host_name": "REPORT-HOST",
            "client_name": "Report Lab",
            "license_status": "valid",
            "license_reference": "license-ref-123",
        },
        [{
            "analyzer_id": "analyzer-1",
            "analyzer_name": "Analyzer One",
            "last_activity_at": event_time,
        }],
        [{
            "event_id": event_id,
            "host_id": host_id,
            "analyzer_id": "analyzer-1",
            "analyzer_name": "Analyzer One",
            "order_reference": order_hash,
            "event_time": event_time,
            "result_count": 1,
        }],
        [],
    )

    login_page = accountability_client.get("/admin/login")
    csrf_token = re.search(
        r'name="csrf_token" value="([^"]+)"', login_page.text
    ).group(1)
    accountability_client.post(
        "/admin/login",
        data={
            "username": "admin@example.test",
            "password": "test-password",
            "csrf_token": csrf_token,
        },
        follow_redirects=False,
    )

    report = accountability_client.get("/admin/reports?period=weekly")
    assert "license-ref-123" in report.text
    assert "<td>1</td>" in report.text
    detail = accountability_client.get(
        "/admin/reports",
        params={
            "period": "weekly",
            "host_id": host_id,
            "analyzer_id": "analyzer-1",
        },
    )
    assert order_hash in detail.text
    assert "Accepted usage-event detail" in detail.text
    assert "<td>Delayed</td>" in detail.text
