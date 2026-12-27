"""Daily, retryable synchronization of non-clinical usage events."""
from __future__ import annotations

import hashlib
import os
import socket
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import httpx

from app.services.database import (
    enqueue_accountability_event,
    get_or_create_accountability_host_id,
    list_connections,
    load_encrypted_accountability_token,
    load_pending_accountability_events,
    load_pending_connection_events,
    mark_connection_events_synced,
    mark_accountability_events_sent,
    note_connection_event_sync_failure,
    note_accountability_sync_failure,
    store_encrypted_accountability_token,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)
SYNC_INTERVAL_SECONDS = 24 * 60 * 60


def _host_id() -> str:
    return get_or_create_accountability_host_id()


def _valid_result_count(report: Dict[str, Any]) -> int:
    results = report.get("results")
    if not isinstance(results, dict):
        return 0
    return sum(
        1 for result in results.values()
        if isinstance(result, dict) and result.get("value") is not None
    )


def record_usage_event(
    report: Dict[str, Any],
    machine_id: int,
    raw_capture_id: int,
    connection_id: Optional[int] = None,
) -> None:
    result_count = _valid_result_count(report)
    if result_count < 1:
        return

    host_id = _host_id()

    order_id = report.get("order", {}).get("sample_id")
    order_reference = str(order_id) if order_id else f"capture:{raw_capture_id}"
    order_hash = hashlib.sha256(
        f"{host_id}:{order_reference}".encode("utf-8")
    ).hexdigest()
    analyzer_name = (
        report.get("meta", {}).get("header", {}).get("sender_name") or ""
    )
    event_id = hashlib.sha256(
        f"{host_id}:{machine_id}:{connection_id}:{order_hash}".encode("utf-8")
    ).hexdigest()
    analyzer_id = (
        f"{machine_id}:connection-{connection_id}"
        if connection_id is not None else str(machine_id)
    )
    payload = {
        "event_id": event_id,
        "host_id": host_id,
        "analyzer_id": analyzer_id,
        "analyzer_name": analyzer_name,
        "connection_id": connection_id,
        "order_reference": order_hash,
        "event_time": datetime.now(timezone.utc).isoformat(),
        "result_count": 1,
    }
    enqueue_accountability_event(event_id, payload)


def is_sync_configured() -> bool:
    return bool(os.getenv("ACCOUNTABILITY_URL", "").strip())


def _host_info() -> Dict[str, str]:
    from app.services.license import verify_license

    license_data = verify_license()
    signature = license_data.get("signature")
    if not isinstance(signature, str) or not signature:
        raise ValueError("Verified license has no signature reference")
    return {
        "host_id": _host_id(),
        "host_name": socket.gethostname(),
        "client_name": os.getenv("LAB_NAME", "PathLabAutomation"),
        "license_status": "valid",
        "license_reference": hashlib.sha256(signature.encode("ascii")).hexdigest(),
    }


def _analyzer_inventory() -> list[Dict[str, Any]]:
    inventory = []
    for row in list_connections():
        analyzer_id = (
            f"{row['machine_id']}:connection-{row['id']}"
            if row.get("machine_id") is not None else f"connection-{row['id']}"
        )
        inventory.append(
            {
                "analyzer_id": analyzer_id,
                "analyzer_name": row.get("machine_name") or row["label"],
                "connection_id": row["id"],
                "connection_type": row["connection_type"],
                "listener_port": row.get("tcp_port"),
                "expected_sender_name": row.get("expected_sender_name"),
                "com_port": row.get("com_port"),
                "baud_rate": row.get("baud_rate"),
                "configured_ip": row.get("analyzer_ip"),
                "observed_local_ip": row.get("local_ip"),
                "observed_local_port": row.get("local_port"),
                "observed_remote_ip": row.get("remote_ip"),
                "observed_remote_port": row.get("remote_port"),
                "status": row.get("status", "Inactive"),
                "last_activity_at": row.get("last_activity_at"),
                "last_communication_result": row.get("last_communication_result"),
            }
        )
    return inventory


def _protect_token(token: str) -> bytes:
    import win32crypt

    return win32crypt.CryptProtectData(
        token.encode("utf-8"), "PathLabAutomation accountability token",
        None, None, None, 0,
    )


def _unprotect_token(encrypted_token: bytes) -> str:
    import win32crypt

    return win32crypt.CryptUnprotectData(encrypted_token, None, None, None, 0)[1].decode("utf-8")


def _host_token(base_url: str, host: Dict[str, str]) -> str:
    encrypted_token = load_encrypted_accountability_token()
    if encrypted_token:
        return _unprotect_token(encrypted_token)

    enrollment_token = os.getenv("ACCOUNTABILITY_ENROLLMENT_TOKEN", "").strip()
    if not enrollment_token:
        raise ValueError(
            "ACCOUNTABILITY_TOKEN or ACCOUNTABILITY_ENROLLMENT_TOKEN must be configured"
        )
    with httpx.Client(timeout=20.0) as client:
        response = client.post(
            f"{base_url}/api/v1/enroll",
            headers={"X-Enrollment-Token": enrollment_token},
            json=host,
        )
        response.raise_for_status()
        issued_token = response.json().get("host_token")
    if not isinstance(issued_token, str) or not issued_token:
        raise ValueError("Accountability service returned no host token")
    store_encrypted_accountability_token(_protect_token(issued_token))
    return issued_token


def sync_pending_events() -> int:
    pending = load_pending_accountability_events()
    event_ids = [item["event_id"] for item in pending]
    base_url = os.getenv("ACCOUNTABILITY_URL", "").strip().rstrip("/")
    parsed_url = urlparse(base_url)
    if not base_url:
        raise ValueError("ACCOUNTABILITY_URL is required")
    if parsed_url.scheme != "https":
        raise ValueError("ACCOUNTABILITY_URL must use HTTPS")

    host = _host_info()
    token = _host_token(base_url, host)
    connection_events = []
    pending_connection_rows = load_pending_connection_events()
    connection_event_ids = [row["id"] for row in pending_connection_rows]
    connection_event_ids_by_remote_id = {}
    for row in pending_connection_rows:
        remote_event_id = hashlib.sha256(
            f"{host['host_id']}:connection:{row['id']}".encode("utf-8")
        ).hexdigest()
        connection_event_ids_by_remote_id[remote_event_id] = row["id"]
        connection_events.append(
            {
                "event_id": remote_event_id,
                "analyzer_id": (
                    f"{row['machine_id']}:connection-{row['connection_id']}"
                    if row.get("machine_id") is not None
                    else f"connection-{row['connection_id']}"
                ),
                "connection_id": row["connection_id"],
                "event_type": row["event_type"],
                "local_ip": row["local_ip"],
                "local_port": row["local_port"],
                "remote_ip": row["remote_ip"],
                "remote_port": row["remote_port"],
                "detail": row["detail"],
                "event_time": row["occurred_at"],
            }
        )

    try:
        with httpx.Client(timeout=20.0) as client:
            response = client.post(
                f"{base_url}/api/v1/sync",
                headers={
                    "X-Host-ID": host["host_id"],
                    "X-Host-Token": token,
                },
                json={
                    "host": host,
                    "analyzers": _analyzer_inventory(),
                    "events": [item["payload"] for item in pending],
                    "connection_events": connection_events,
                },
            )
            response.raise_for_status()
            body = response.json()
            accepted = body.get("accepted_event_ids")
            if not isinstance(accepted, list) or not all(
                isinstance(event_id, str) for event_id in accepted
            ):
                raise ValueError("Accountability service returned an invalid acknowledgment")
            accepted_connections = body.get("accepted_connection_event_ids")
            if not isinstance(accepted_connections, list) or not all(
                isinstance(event_id, str) for event_id in accepted_connections
            ):
                raise ValueError(
                    "Accountability service returned an invalid connection acknowledgment"
                )
    except Exception as exc:
        note_accountability_sync_failure(event_ids, type(exc).__name__)
        note_connection_event_sync_failure(connection_event_ids, type(exc).__name__)
        raise

    accepted_ids = [event_id for event_id in accepted if event_id in event_ids]
    mark_accountability_events_sent(accepted_ids)
    if len(accepted_ids) != len(event_ids):
        rejected_ids = [event_id for event_id in event_ids if event_id not in accepted_ids]
        note_accountability_sync_failure(rejected_ids, "UnacknowledgedEvent")
    accepted_local_connection_ids = [
        connection_event_ids_by_remote_id[event_id]
        for event_id in accepted_connections
        if event_id in connection_event_ids_by_remote_id
    ]
    mark_connection_events_synced(accepted_local_connection_ids)
    if len(accepted_local_connection_ids) != len(connection_event_ids):
        note_connection_event_sync_failure(
            [
                event_id for event_id in connection_event_ids
                if event_id not in accepted_local_connection_ids
            ],
            "UnacknowledgedConnectionEvent",
        )
    return len(accepted_ids)


def sync_worker(stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        try:
            sync_pending_events()
        except Exception:
            logger.exception("Accountability sync failed; events remain queued for retry")
        if stop_event.wait(SYNC_INTERVAL_SECONDS):
            return
