import hashlib
import json
import sys

import pytest

from app.services import accountability_client, database, license


@pytest.fixture
def isolated_databases(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "RAW_DB_PATH", tmp_path / "raw.sqlite3")
    monkeypatch.setattr(database, "DECODED_DB_PATH", tmp_path / "decoded.sqlite3")
    monkeypatch.setattr(database, "MAPPING_DB_PATH", tmp_path / "mapping.sqlite3")
    database.init_databases()


def test_usage_event_is_idempotent_and_excludes_patient_data(
    isolated_databases, monkeypatch
):
    monkeypatch.setattr(accountability_client, "_host_id", lambda: "host-identity")
    report = {
        "patient": {"patient_id": "patient-123"},
        "order": {"sample_id": "order-456"},
        "meta": {"header": {"sender_name": "Analyzer A"}},
        "results": {"WBC": {"value": 4.2}},
    }

    accountability_client.record_usage_event(report, 12, 88, connection_id=3)
    accountability_client.record_usage_event(report, 12, 89, connection_id=3)

    pending = database.load_pending_accountability_events()
    assert len(pending) == 1
    payload = pending[0]["payload"]
    assert payload["analyzer_id"] == "12:connection-3"
    assert payload["result_count"] == 1
    assert "patient-123" not in json.dumps(payload)
    assert "order-456" not in json.dumps(payload)


def test_accountability_host_identity_is_stable_in_local_database(isolated_databases):
    first = database.get_or_create_accountability_host_id()

    assert database.get_or_create_accountability_host_id() == first
    assert len(first) == 32


def test_host_report_uses_nonreversible_license_reference(
    isolated_databases, monkeypatch
):
    monkeypatch.setattr(license, "verify_license", lambda: {"signature": "signed-data"})

    host_info = accountability_client._host_info()

    assert host_info["license_status"] == "valid"
    assert host_info["license_reference"] == hashlib.sha256(b"signed-data").hexdigest()
    assert host_info["license_reference"] != "signed-data"


def test_connection_and_raw_capture_keep_analyzer_attribution(isolated_databases):
    user_id = database.upsert_user("Test laboratory")
    machine_id = database.upsert_machine(user_id, "Analyzer A")
    connection_id = database.create_connection(
        "Analyzer A",
        "network",
        tcp_port=5201,
        machine_id=machine_id,
        analyzer_ip="192.0.2.10",
    )

    database.record_connection_active(
        connection_id, "192.0.2.2", 5201, "192.0.2.10", 49152
    )
    raw_id = database.save_raw_capture(
        "socket",
        "sample packet",
        connection_id=connection_id,
        machine_id=machine_id,
        remote_ip="192.0.2.10",
        remote_port=49152,
    )
    database.update_raw_capture_attribution(
        raw_id, "Analyzer A", machine_id, "configured_port_header_matched"
    )

    machine = database.load_machines(user_id)[0]
    capture = database.load_raw_capture(raw_id)
    assert machine["status"] == "Active"
    assert capture["machine_id"] == machine_id
    assert capture["connection_id"] == connection_id
    assert capture["sender_name"] == "Analyzer A"
    assert capture["remote_port"] == 49152

    database.mark_connections_inactive_after_restart()
    assert database.load_machines(user_id)[0]["status"] == "Inactive"
    database.record_connection_active(
        connection_id, "192.0.2.2", 5201, "192.0.2.10", 49152
    )
    database.record_connection_inactive(connection_id)
    assert database.load_machines(user_id)[0]["status"] == "Inactive"


def test_connection_event_outbox_catches_up_beyond_one_batch(isolated_databases):
    with database._connect(database.MAPPING_DB_PATH) as conn:
        conn.executemany(
            """
            INSERT INTO analyzer_connection_events
                (connection_id, event_type, detail)
            VALUES (1, 'connected', ?)
            """,
            [(f"event-{index}",) for index in range(502)],
        )
        conn.commit()

    first_batch = database.load_pending_connection_events()
    assert len(first_batch) == 500
    database.mark_connection_events_synced([row["id"] for row in first_batch])

    remaining = database.load_pending_connection_events()
    assert len(remaining) == 2
    database.note_connection_event_sync_failure(
        [row["id"] for row in remaining], "NetworkError"
    )
    with database._connect(database.MAPPING_DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT accountability_attempt_count, accountability_last_attempt_at,
                   accountability_last_error
            FROM analyzer_connection_events WHERE id = ?
            """,
            (remaining[0]["id"],),
        ).fetchone()
    assert row["accountability_attempt_count"] == 1
    assert row["accountability_last_attempt_at"]
    assert row["accountability_last_error"] == "NetworkError"


def test_sync_marks_connection_events_only_after_server_ack(
    isolated_databases, monkeypatch
):
    database.record_connection_active(1, "192.0.2.1", 5201, "192.0.2.2", 40000)
    monkeypatch.setenv("ACCOUNTABILITY_URL", "https://accountability.example.test")
    monkeypatch.setattr(
        accountability_client,
        "_host_info",
        lambda: {
            "host_id": "host-identity-123",
            "host_name": "LAB-HOST",
            "client_name": "Test Lab",
            "license_status": "valid",
            "license_reference": "license-reference-hash",
        },
    )
    monkeypatch.setattr(accountability_client, "_host_token", lambda *_: "token")
    monkeypatch.setattr(accountability_client, "_analyzer_inventory", lambda: [])

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return self.body

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, _url, *, headers, json):
            assert headers["X-Host-ID"] == "host-identity-123"
            response = Response()
            response.body = {
                "accepted_event_ids": [],
                "accepted_connection_event_ids": [
                    event["event_id"] for event in json["connection_events"]
                ],
            }
            return response

    monkeypatch.setattr(accountability_client.httpx, "Client", Client)

    assert accountability_client.sync_pending_events() == 0
    assert database.load_pending_connection_events() == []


def test_duplicate_tcp_listener_ports_are_rejected(isolated_databases):
    database.create_connection("Analyzer A", "network", tcp_port=5201)

    with pytest.raises(ValueError, match="already configured"):
        database.create_connection("Analyzer B", "network", tcp_port=5201)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI is required")
def test_accountability_token_is_protected_with_dpapi():
    token = "random-host-token"

    encrypted = accountability_client._protect_token(token)

    assert token.encode("utf-8") not in encrypted
    assert accountability_client._unprotect_token(encrypted) == token
