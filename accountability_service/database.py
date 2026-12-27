from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional


def _database_path() -> Path:
    configured = os.getenv("ACCOUNTABILITY_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parent / "data" / "accountability.sqlite3"


def _connect() -> sqlite3.Connection:
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS hosts (
                host_id TEXT PRIMARY KEY,
                host_name TEXT NOT NULL,
                client_name TEXT NOT NULL,
                license_reference TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'approved', 'blocked')),
                token_hash TEXT NOT NULL,
                license_status TEXT NOT NULL DEFAULT 'unknown',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_sync_at TEXT
            );
            CREATE TABLE IF NOT EXISTS analyzers (
                host_id TEXT NOT NULL,
                analyzer_id TEXT NOT NULL,
                analyzer_name TEXT NOT NULL,
                connection_id INTEGER,
                connection_type TEXT,
                listener_port INTEGER,
                expected_sender_name TEXT,
                com_port TEXT,
                baud_rate INTEGER,
                configured_ip TEXT,
                observed_local_ip TEXT,
                observed_local_port INTEGER,
                observed_remote_ip TEXT,
                observed_remote_port INTEGER,
                status TEXT NOT NULL DEFAULT 'Inactive',
                last_activity_at TEXT,
                last_communication_result TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (host_id, analyzer_id),
                FOREIGN KEY(host_id) REFERENCES hosts(host_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS usage_events (
                event_id TEXT PRIMARY KEY,
                host_id TEXT NOT NULL,
                analyzer_id TEXT NOT NULL,
                analyzer_name TEXT NOT NULL,
                order_reference TEXT NOT NULL,
                event_time TEXT NOT NULL,
                result_count INTEGER NOT NULL CHECK (result_count = 1),
                delayed INTEGER NOT NULL DEFAULT 0,
                received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(host_id) REFERENCES hosts(host_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_usage_events_time
                ON usage_events(event_time);
            CREATE TABLE IF NOT EXISTS connection_events (
                event_id TEXT PRIMARY KEY,
                host_id TEXT NOT NULL,
                analyzer_id TEXT NOT NULL,
                connection_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                local_ip TEXT,
                local_port INTEGER,
                remote_ip TEXT,
                remote_port INTEGER,
                detail TEXT,
                event_time TEXT NOT NULL,
                received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(host_id) REFERENCES hosts(host_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_connection_events_time
                ON connection_events(event_time);
            CREATE TABLE IF NOT EXISTS monthly_aggregates (
                month TEXT NOT NULL,
                host_id TEXT NOT NULL,
                analyzer_id TEXT NOT NULL,
                test_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (month, host_id, analyzer_id),
                FOREIGN KEY(host_id) REFERENCES hosts(host_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS audit_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                target TEXT,
                occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_audit_records_time
                ON audit_records(occurred_at);
            """
        )
        analyzer_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(analyzers)").fetchall()
        }
        if "expected_sender_name" not in analyzer_columns:
            conn.execute("ALTER TABLE analyzers ADD COLUMN expected_sender_name TEXT")
        host_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(hosts)").fetchall()
        }
        if "license_reference" not in host_columns:
            conn.execute("ALTER TABLE hosts ADD COLUMN license_reference TEXT NOT NULL DEFAULT ''")
        usage_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(usage_events)").fetchall()
        }
        if "delayed" not in usage_columns:
            conn.execute("ALTER TABLE usage_events ADD COLUMN delayed INTEGER NOT NULL DEFAULT 0")


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def enroll_host(
    host_id: str,
    host_name: str,
    client_name: str,
    token: str,
    license_reference: str = "",
    license_status: str = "unknown",
) -> str:
    token_hash = _token_digest(token)
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO hosts (
                host_id, host_name, client_name, token_hash, license_reference,
                license_status
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                host_id, host_name, client_name, token_hash, license_reference,
                license_status,
            ),
        )
    return "pending"


def host_exists(host_id: str) -> bool:
    with _connect() as conn:
        return conn.execute(
            "SELECT 1 FROM hosts WHERE host_id = ?",
            (host_id,),
        ).fetchone() is not None


def authenticate_host(host_id: str, token: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT host_id, status, token_hash FROM hosts WHERE host_id = ?",
            (host_id,),
        ).fetchone()
    if not row or not hmac.compare_digest(row["token_hash"], _token_digest(token)):
        return None
    return dict(row)


def save_sync(
    host: Dict[str, Any],
    analyzers: Iterable[Dict[str, Any]],
    events: Iterable[Dict[str, Any]],
    connection_events: Iterable[Dict[str, Any]],
) -> tuple[list[str], list[str]]:
    host_id = host["host_id"]
    accepted_event_ids = []
    accepted_connection_event_ids = []
    with _connect() as conn:
        conn.execute(
            """
            UPDATE hosts SET host_name = ?, client_name = ?, license_status = ?,
                license_reference = ?, last_sync_at = CURRENT_TIMESTAMP
            WHERE host_id = ?
            """,
            (
                host["host_name"], host["client_name"], host["license_status"],
                host.get("license_reference", ""), host_id,
            ),
        )
        for analyzer in analyzers:
            conn.execute(
                """
                INSERT INTO analyzers (
                    host_id, analyzer_id, analyzer_name, connection_id, connection_type,
                    listener_port, expected_sender_name, com_port, baud_rate, configured_ip,
                    observed_local_ip, observed_local_port, observed_remote_ip,
                    observed_remote_port, status, last_activity_at,
                    last_communication_result, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(host_id, analyzer_id) DO UPDATE SET
                    analyzer_name = excluded.analyzer_name,
                    connection_id = excluded.connection_id,
                    connection_type = excluded.connection_type,
                    listener_port = excluded.listener_port,
                    expected_sender_name = excluded.expected_sender_name,
                    com_port = excluded.com_port,
                    baud_rate = excluded.baud_rate,
                    configured_ip = excluded.configured_ip,
                    observed_local_ip = excluded.observed_local_ip,
                    observed_local_port = excluded.observed_local_port,
                    observed_remote_ip = excluded.observed_remote_ip,
                    observed_remote_port = excluded.observed_remote_port,
                    status = excluded.status,
                    last_activity_at = excluded.last_activity_at,
                    last_communication_result = excluded.last_communication_result,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    host_id, analyzer["analyzer_id"], analyzer["analyzer_name"],
                    analyzer.get("connection_id"), analyzer.get("connection_type"),
                    analyzer.get("listener_port"), analyzer.get("expected_sender_name"),
                    analyzer.get("com_port"),
                    analyzer.get("baud_rate"), analyzer.get("configured_ip"),
                    analyzer.get("observed_local_ip"), analyzer.get("observed_local_port"),
                    analyzer.get("observed_remote_ip"), analyzer.get("observed_remote_port"),
                    analyzer.get("status", "Inactive"), analyzer.get("last_activity_at"),
                    analyzer.get("last_communication_result"),
                ),
            )

        for event in events:
            event_time = event["event_time"]
            parsed_event_time = datetime.fromisoformat(event_time.replace("Z", "+00:00"))
            if parsed_event_time.tzinfo is None:
                parsed_event_time = parsed_event_time.replace(tzinfo=timezone.utc)
            is_delayed = int(
                datetime.now(timezone.utc) - parsed_event_time.astimezone(timezone.utc)
                > timedelta(hours=24)
            )
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO usage_events (
                    event_id, host_id, analyzer_id, analyzer_name,
                    order_reference, event_time, result_count, delayed
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    event["event_id"], host_id, event["analyzer_id"],
                    event["analyzer_name"], event["order_reference"],
                    event_time, is_delayed,
                ),
            )
            accepted_event_ids.append(event["event_id"])
            if cursor.rowcount:
                month = event["event_time"][:7]
                conn.execute(
                    """
                    INSERT INTO monthly_aggregates (month, host_id, analyzer_id, test_count)
                    VALUES (?, ?, ?, 1)
                    ON CONFLICT(month, host_id, analyzer_id) DO UPDATE SET
                        test_count = monthly_aggregates.test_count + 1,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (month, host_id, event["analyzer_id"]),
                )

        for event in connection_events:
            conn.execute(
                """
                INSERT OR IGNORE INTO connection_events (
                    event_id, host_id, analyzer_id, connection_id, event_type,
                    local_ip, local_port, remote_ip, remote_port, detail, event_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["event_id"], host_id, event["analyzer_id"],
                    event["connection_id"], event["event_type"],
                    event.get("local_ip"), event.get("local_port"),
                    event.get("remote_ip"), event.get("remote_port"),
                    event.get("detail"), event["event_time"],
                ),
            )
            accepted_connection_event_ids.append(event["event_id"])
    return accepted_event_ids, accepted_connection_event_ids


def run_retention(now: Optional[datetime] = None) -> None:
    current = now or datetime.now(timezone.utc)
    event_cutoff = (current - timedelta(days=365)).isoformat()
    archive_cutoff = (current - timedelta(days=365 * 5)).strftime("%Y-%m")
    audit_cutoff = (current - timedelta(days=365 * 5)).isoformat()
    with _connect() as conn:
        conn.execute("DELETE FROM usage_events WHERE event_time < ?", (event_cutoff,))
        conn.execute("DELETE FROM connection_events WHERE event_time < ?", (event_cutoff,))
        conn.execute("DELETE FROM monthly_aggregates WHERE month < ?", (archive_cutoff,))
        conn.execute("DELETE FROM audit_records WHERE occurred_at < ?", (audit_cutoff,))


def audit(actor: str, action: str, target: Optional[str] = None) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO audit_records (actor, action, target) VALUES (?, ?, ?)",
            (actor, action, target),
        )


def list_hosts() -> list[Dict[str, Any]]:
    with _connect() as conn:
        return [
            dict(row) for row in conn.execute(
                "SELECT * FROM hosts ORDER BY status, host_name"
            ).fetchall()
        ]


def set_host_status(host_id: str, status: str) -> None:
    with _connect() as conn:
        conn.execute("UPDATE hosts SET status = ? WHERE host_id = ?", (status, host_id))


def report_counts(
    start_date: str,
    end_date: str,
    host_id: Optional[str] = None,
    analyzer_id: Optional[str] = None,
) -> list[Dict[str, Any]]:
    conditions = ["date(e.event_time) BETWEEN date(?) AND date(?)"]
    params: list[Any] = [start_date, end_date]
    if host_id:
        conditions.append("e.host_id = ?")
        params.append(host_id)
    if analyzer_id:
        conditions.append("e.analyzer_id = ?")
        params.append(analyzer_id)
    with _connect() as conn:
        rows = conn.execute(
            f"""
            SELECT h.host_name, h.client_name, h.license_reference,
                   h.license_status, h.last_sync_at, a.analyzer_name,
                   a.last_activity_at, e.host_id,
                   e.analyzer_id, COUNT(*) AS test_count,
                   SUM(e.delayed) AS delayed_count
            FROM usage_events e
            JOIN hosts h ON h.host_id = e.host_id
            LEFT JOIN analyzers a
              ON a.host_id = e.host_id AND a.analyzer_id = e.analyzer_id
            WHERE {" AND ".join(conditions)}
            GROUP BY e.host_id, e.analyzer_id, h.host_name, h.client_name,
                     h.license_reference, h.license_status, h.last_sync_at,
                     a.last_activity_at, a.analyzer_name
            ORDER BY h.host_name, a.analyzer_name
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]


def list_usage_events(
    start_date: str,
    end_date: str,
    host_id: Optional[str] = None,
    analyzer_id: Optional[str] = None,
) -> list[Dict[str, Any]]:
    conditions = ["date(e.event_time) BETWEEN date(?) AND date(?)"]
    params: list[Any] = [start_date, end_date]
    if host_id:
        conditions.append("e.host_id = ?")
        params.append(host_id)
    if analyzer_id:
        conditions.append("e.analyzer_id = ?")
        params.append(analyzer_id)
    with _connect() as conn:
        return [
            dict(row) for row in conn.execute(
                f"""
                SELECT e.event_time, e.host_id, e.analyzer_id,
                       COALESCE(a.analyzer_name, e.analyzer_name) AS analyzer_name,
                       e.order_reference, e.delayed, e.received_at
                FROM usage_events e
                LEFT JOIN analyzers a
                  ON a.host_id = e.host_id AND a.analyzer_id = e.analyzer_id
                WHERE {" AND ".join(conditions)}
                ORDER BY e.event_time DESC
                LIMIT 500
                """,
                params,
            ).fetchall()
        ]


def list_recent_audits(limit: int = 100) -> list[Dict[str, Any]]:
    with _connect() as conn:
        return [
            dict(row) for row in conn.execute(
                """
                SELECT actor, action, target, occurred_at
                FROM audit_records
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        ]


def list_analyzers() -> list[Dict[str, Any]]:
    with _connect() as conn:
        return [
            dict(row) for row in conn.execute(
                """
                SELECT a.*, h.host_name, h.client_name
                FROM analyzers a JOIN hosts h ON h.host_id = a.host_id
                ORDER BY h.host_name, a.analyzer_name
                """
            ).fetchall()
        ]


def list_monthly_aggregates() -> list[Dict[str, Any]]:
    with _connect() as conn:
        return [
            dict(row) for row in conn.execute(
                """
                SELECT month, host_id, analyzer_id, test_count
                FROM monthly_aggregates ORDER BY month DESC, host_id, analyzer_id
                """
            ).fetchall()
        ]
