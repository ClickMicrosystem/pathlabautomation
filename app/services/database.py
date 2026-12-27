"""Lightweight SQLite persistence for raw captures and decoded reports."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, Optional


BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
RAW_DB_PATH = DATA_DIR / "raw_captures.sqlite3"
DECODED_DB_PATH = DATA_DIR / "decoded_results.sqlite3"
MAPPING_DB_PATH = DATA_DIR / "mapping_config.sqlite3"

_lock = threading.Lock()


def _ensure_columns(
    conn: sqlite3.Connection,
    table: str,
    columns: Dict[str, str],
) -> None:
    present = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }
    for column, definition in columns.items():
        if column not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _init_raw_db() -> None:
    with _connect(RAW_DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS raw_captures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                filename TEXT,
                payload TEXT NOT NULL,
                received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                connection_id INTEGER,
                machine_id INTEGER,
                host_name TEXT,
                local_ip TEXT,
                local_port INTEGER,
                remote_ip TEXT,
                remote_port INTEGER,
                sender_name TEXT,
                attribution_status TEXT NOT NULL DEFAULT 'unknown'
            )
            """
        )
        _ensure_columns(
            conn,
            "raw_captures",
            {
                "connection_id": "INTEGER",
                "machine_id": "INTEGER",
                "host_name": "TEXT",
                "local_ip": "TEXT",
                "local_port": "INTEGER",
                "remote_ip": "TEXT",
                "remote_port": "INTEGER",
                "sender_name": "TEXT",
                "attribution_status": "TEXT NOT NULL DEFAULT 'unknown'",
            },
        )
        conn.commit()


def _init_decoded_db() -> None:
    with _connect(DECODED_DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS decoded_captures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                raw_capture_id INTEGER,
                payload TEXT NOT NULL,
                decoded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                machine_id INTEGER,
                host_id TEXT,
                FOREIGN KEY(raw_capture_id) REFERENCES raw_captures(id)
            )
            """
        )
        _ensure_columns(
            conn,
            "decoded_captures",
            {"machine_id": "INTEGER", "host_id": "TEXT"},
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS accountability_outbox (
                event_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                sent_at TEXT,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS accountability_credentials (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                encrypted_token BLOB NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS accountability_identity (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                host_id TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def _init_mapping_db() -> None:
    with _connect(MAPPING_DB_PATH) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_name TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS machines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                machine_name TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, machine_name),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analyzer_connections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL,
                connection_type TEXT NOT NULL CHECK (connection_type IN ('network','serial')),
                tcp_port INTEGER,
                com_port TEXT,
                baud_rate INTEGER,
                machine_id INTEGER,
                analyzer_ip TEXT,
                expected_sender_name TEXT,
                enabled INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'Inactive',
                local_ip TEXT,
                local_port INTEGER,
                remote_ip TEXT,
                remote_port INTEGER,
                connected_at TEXT,
                disconnected_at TEXT,
                last_activity_at TEXT,
                last_communication_result TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(machine_id) REFERENCES machines(id) ON DELETE SET NULL
            )
            """
        )
        _ensure_columns(
            conn,
            "analyzer_connections",
            {
                "machine_id": "INTEGER",
                "analyzer_ip": "TEXT",
                "expected_sender_name": "TEXT",
                "status": "TEXT NOT NULL DEFAULT 'Inactive'",
                "local_ip": "TEXT",
                "local_port": "INTEGER",
                "remote_ip": "TEXT",
                "remote_port": "INTEGER",
                "connected_at": "TEXT",
                "disconnected_at": "TEXT",
                "last_activity_at": "TEXT",
                "last_communication_result": "TEXT",
            },
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analyzer_connection_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                connection_id INTEGER NOT NULL,
                machine_id INTEGER,
                event_type TEXT NOT NULL,
                local_ip TEXT,
                local_port INTEGER,
                remote_ip TEXT,
                remote_port INTEGER,
                detail TEXT,
                occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                accountability_synced_at TEXT,
                accountability_attempt_count INTEGER NOT NULL DEFAULT 0,
                accountability_last_attempt_at TEXT,
                accountability_last_error TEXT,
                FOREIGN KEY(connection_id) REFERENCES analyzer_connections(id) ON DELETE CASCADE
            )
            """
        )
        _ensure_columns(
            conn,
            "analyzer_connection_events",
            {
                "accountability_synced_at": "TEXT",
                "accountability_attempt_count": "INTEGER NOT NULL DEFAULT 0",
                "accountability_last_attempt_at": "TEXT",
                "accountability_last_error": "TEXT",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_analyzer_connection_events_time
            ON analyzer_connection_events(connection_id, occurred_at DESC)
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO analyzer_connections
                (id, label, connection_type, tcp_port, com_port, baud_rate, enabled)
            VALUES (1, 'Default Network', 'network', 5000, NULL, NULL, 1)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS machine_test_master (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine_id INTEGER NOT NULL,
                test_id TEXT NOT NULL,
                test_type TEXT,
                category TEXT,
                test_name TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(machine_id, test_id),
                FOREIGN KEY(machine_id) REFERENCES machines(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lab_test_master (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                test_id TEXT NOT NULL UNIQUE,
                test_type TEXT,
                category TEXT,
                test_name TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS test_mappings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                machine_id INTEGER NOT NULL,
                machine_test_master_id INTEGER NOT NULL,
                lab_test_master_id INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, machine_id, machine_test_master_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(machine_id) REFERENCES machines(id) ON DELETE CASCADE,
                FOREIGN KEY(machine_test_master_id) REFERENCES machine_test_master(id) ON DELETE CASCADE,
                FOREIGN KEY(lab_test_master_id) REFERENCES lab_test_master(id) ON DELETE CASCADE
            )
            """
        )

        # Backward-compatible migration from the earlier installation tables.
        existing_tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "installations" in existing_tables and "installation_mappings" in existing_tables:
            conn.execute(
                """
                INSERT OR IGNORE INTO users (id, user_name, created_at, updated_at)
                SELECT id, customer_name, created_at, updated_at FROM installations
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO machines (id, user_id, machine_name, created_at, updated_at)
                SELECT im.id, i.id, i.device_name, i.created_at, i.updated_at
                FROM installations i
                JOIN installation_mappings im ON im.installation_id = i.id
                GROUP BY i.id, i.device_name
                """
            )
        conn.commit()


def init_databases() -> None:
    with _lock:
        _init_raw_db()
        _init_decoded_db()
        _init_mapping_db()


def save_raw_capture(
    source: str,
    payload: str,
    filename: Optional[str] = None,
    connection_id: Optional[int] = None,
    machine_id: Optional[int] = None,
    host_name: Optional[str] = None,
    local_ip: Optional[str] = None,
    local_port: Optional[int] = None,
    remote_ip: Optional[str] = None,
    remote_port: Optional[int] = None,
) -> int:
    init_databases()
    with _lock, _connect(RAW_DB_PATH) as conn:
        cursor = conn.execute(
            """
            INSERT INTO raw_captures (
                source, filename, payload, connection_id, machine_id, host_name,
                local_ip, local_port, remote_ip, remote_port, attribution_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source, filename, payload, connection_id, machine_id, host_name,
                local_ip, local_port, remote_ip, remote_port,
                "configured_port" if machine_id is not None else "unknown",
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def update_raw_capture_attribution(
    raw_capture_id: int,
    sender_name: Optional[str],
    machine_id: Optional[int],
    attribution_status: str,
) -> None:
    init_databases()
    with _lock, _connect(RAW_DB_PATH) as conn:
        conn.execute(
            """
            UPDATE raw_captures
            SET sender_name = ?, machine_id = ?, attribution_status = ?
            WHERE id = ?
            """,
            (sender_name, machine_id, attribution_status, raw_capture_id),
        )
        conn.commit()


def load_raw_captures(limit: int = 100) -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(RAW_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT id, source, filename, payload, connection_id, machine_id,
                   host_name, local_ip, local_port, remote_ip, remote_port,
                   sender_name, attribution_status,
                   datetime(received_at, 'localtime') AS received_at
            FROM raw_captures
            """
            "ORDER BY datetime(received_at) DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def load_raw_capture(raw_capture_id: int) -> Optional[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(RAW_DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT id, source, filename, payload, connection_id, machine_id,
                   host_name, local_ip, local_port, remote_ip, remote_port,
                   sender_name, attribution_status,
                   datetime(received_at, 'localtime') AS received_at
            FROM raw_captures WHERE id = ?
            """,
            (raw_capture_id,),
        ).fetchone()
        return dict(row) if row else None


def save_decoded_capture(
    source: str,
    payload: Dict[str, Any],
    raw_capture_id: Optional[int] = None,
    machine_id: Optional[int] = None,
    host_id: Optional[str] = None,
) -> int:
    init_databases()
    with _lock, _connect(DECODED_DB_PATH) as conn:
        cursor = conn.execute(
            """
            INSERT INTO decoded_captures (source, raw_capture_id, payload, machine_id, host_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                source, raw_capture_id, json.dumps(payload, ensure_ascii=False),
                machine_id, host_id,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def update_decoded_capture_attribution(
    raw_capture_id: int,
    machine_id: Optional[int],
    host_id: Optional[str] = None,
) -> None:
    init_databases()
    with _lock, _connect(DECODED_DB_PATH) as conn:
        conn.execute(
            """
            UPDATE decoded_captures
            SET machine_id = ?, host_id = ?
            WHERE raw_capture_id = ?
            """,
            (machine_id, host_id, raw_capture_id),
        )
        conn.commit()


def enqueue_accountability_event(event_id: str, payload: Dict[str, Any]) -> None:
    init_databases()
    with _lock, _connect(DECODED_DB_PATH) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO accountability_outbox (event_id, payload)
            VALUES (?, ?)
            """,
            (event_id, json.dumps(payload, sort_keys=True, separators=(",", ":"))),
        )
        conn.commit()


def load_pending_accountability_events(limit: int = 500) -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(DECODED_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT event_id, payload FROM accountability_outbox
            WHERE sent_at IS NULL
            ORDER BY datetime(created_at), event_id
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [
            {"event_id": row["event_id"], "payload": json.loads(row["payload"])}
            for row in rows
        ]


def mark_accountability_events_sent(event_ids: list[str]) -> None:
    if not event_ids:
        return
    init_databases()
    placeholders = ",".join("?" for _ in event_ids)
    with _lock, _connect(DECODED_DB_PATH) as conn:
        conn.execute(
            f"""
            UPDATE accountability_outbox
            SET sent_at = CURRENT_TIMESTAMP, attempt_count = attempt_count + 1,
                last_error = NULL
            WHERE event_id IN ({placeholders})
            """,
            event_ids,
        )
        conn.commit()


def note_accountability_sync_failure(event_ids: list[str], error_type: str) -> None:
    if not event_ids:
        return
    init_databases()
    placeholders = ",".join("?" for _ in event_ids)
    with _lock, _connect(DECODED_DB_PATH) as conn:
        conn.execute(
            f"""
            UPDATE accountability_outbox
            SET attempt_count = attempt_count + 1, last_error = ?
            WHERE event_id IN ({placeholders}) AND sent_at IS NULL
            """,
            [error_type, *event_ids],
        )
        conn.commit()


def store_encrypted_accountability_token(encrypted_token: bytes) -> None:
    init_databases()
    with _lock, _connect(DECODED_DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO accountability_credentials (id, encrypted_token)
            VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET
                encrypted_token = excluded.encrypted_token,
                updated_at = CURRENT_TIMESTAMP
            """,
            (encrypted_token,),
        )
        conn.commit()


def get_or_create_accountability_host_id() -> str:
    init_databases()
    with _lock, _connect(DECODED_DB_PATH) as conn:
        row = conn.execute(
            "SELECT host_id FROM accountability_identity WHERE id = 1"
        ).fetchone()
        if row:
            return str(row["host_id"])
        host_id = uuid.uuid4().hex
        conn.execute(
            "INSERT OR IGNORE INTO accountability_identity (id, host_id) VALUES (1, ?)",
            (host_id,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT host_id FROM accountability_identity WHERE id = 1"
        ).fetchone()
        if not row:
            raise RuntimeError("Unable to create accountability host identity")
        return str(row["host_id"])


def load_encrypted_accountability_token() -> Optional[bytes]:
    init_databases()
    with _lock, _connect(DECODED_DB_PATH) as conn:
        row = conn.execute(
            "SELECT encrypted_token FROM accountability_credentials WHERE id = 1"
        ).fetchone()
        return bytes(row["encrypted_token"]) if row else None


def upsert_user(user_name: str) -> int:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO users (user_name)
            VALUES (?)
            ON CONFLICT(user_name)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            """,
            (user_name,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id FROM users WHERE user_name = ?",
            (user_name,),
        ).fetchone()
        return int(row["id"])


def upsert_machine(user_id: int, machine_name: str) -> int:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO machines (user_id, machine_name)
            VALUES (?, ?)
            ON CONFLICT(user_id, machine_name)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            """,
            (user_id, machine_name),
        )
        conn.execute(
            "UPDATE users SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (user_id,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id FROM machines WHERE user_id = ? AND machine_name = ?",
            (user_id, machine_name),
        ).fetchone()
        return int(row["id"])


def load_users() -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute("SELECT id, user_name FROM users ORDER BY user_name ASC").fetchall()
        return [dict(row) for row in rows]


def load_machines(user_id: int) -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT m.id, m.user_id, m.machine_name,
                   CASE WHEN SUM(CASE WHEN ac.status = 'Active' THEN 1 ELSE 0 END) > 0
                        THEN 'Active' ELSE 'Inactive' END AS status,
                   MAX(ac.tcp_port) AS tcp_port,
                   MAX(COALESCE(ac.remote_ip, ac.analyzer_ip)) AS analyzer_ip,
                   MAX(ac.remote_port) AS remote_port,
                   MAX(ac.last_activity_at) AS last_activity_at
            FROM machines m
            LEFT JOIN analyzer_connections ac ON ac.machine_id = m.id
            WHERE m.user_id = ?
            GROUP BY m.id, m.user_id, m.machine_name
            ORDER BY m.machine_name ASC
            """,
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def list_connections() -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT ac.*, m.machine_name
            FROM analyzer_connections ac
            LEFT JOIN machines m ON m.id = ac.machine_id
            ORDER BY ac.id ASC
            """
        ).fetchall()
        return [dict(row) for row in rows]


def get_connection(connection_id: int) -> Optional[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT ac.*, m.machine_name
            FROM analyzer_connections ac
            LEFT JOIN machines m ON m.id = ac.machine_id
            WHERE ac.id = ?
            """,
            (connection_id,),
        ).fetchone()
        return dict(row) if row else None


def create_connection(
    label: str,
    connection_type: str,
    tcp_port: Optional[int] = None,
    com_port: Optional[str] = None,
    baud_rate: Optional[int] = None,
    machine_id: Optional[int] = None,
    analyzer_ip: Optional[str] = None,
    expected_sender_name: Optional[str] = None,
    enabled: bool = True,
) -> int:
    if connection_type not in ("network", "serial"):
        raise ValueError("Unsupported analyzer connection type")
    if connection_type == "network":
        if tcp_port is None or not 1 <= tcp_port <= 65535:
            raise ValueError("TCP port must be between 1 and 65535")
    elif not com_port:
        raise ValueError("A COM port is required for serial connections")

    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        if connection_type == "network":
            duplicate = conn.execute(
                """
                SELECT id FROM analyzer_connections
                WHERE connection_type = 'network' AND tcp_port = ?
                """,
                (tcp_port,),
            ).fetchone()
            if duplicate:
                raise ValueError(f"TCP port {tcp_port} is already configured")
        cursor = conn.execute(
            """
            INSERT INTO analyzer_connections
                (label, connection_type, tcp_port, com_port, baud_rate,
                 machine_id, analyzer_ip, expected_sender_name, enabled)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                label, connection_type, tcp_port, com_port, baud_rate,
                machine_id, analyzer_ip, expected_sender_name, 1 if enabled else 0,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def assign_connection_machine(connection_id: int, machine_id: int) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.execute(
            "UPDATE analyzer_connections SET machine_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (machine_id, connection_id),
        )
        conn.commit()


def record_connection_active(
    connection_id: int,
    local_ip: Optional[str],
    local_port: Optional[int],
    remote_ip: Optional[str],
    remote_port: Optional[int],
) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        row = conn.execute(
            "SELECT machine_id FROM analyzer_connections WHERE id = ?",
            (connection_id,),
        ).fetchone()
        if not row:
            return
        conn.execute(
            """
            UPDATE analyzer_connections
            SET status = 'Active', local_ip = ?, local_port = ?,
                remote_ip = ?, remote_port = ?,
                connected_at = CASE WHEN status = 'Inactive' THEN CURRENT_TIMESTAMP ELSE connected_at END,
                disconnected_at = NULL, last_activity_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (local_ip, local_port, remote_ip, remote_port, connection_id),
        )
        conn.execute(
            """
            INSERT INTO analyzer_connection_events
                (connection_id, machine_id, event_type, local_ip, local_port,
                 remote_ip, remote_port)
            VALUES (?, ?, 'connected', ?, ?, ?, ?)
            """,
            (
                connection_id, row["machine_id"], local_ip, local_port,
                remote_ip, remote_port,
            ),
        )
        conn.commit()


def record_connection_activity(connection_id: int) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.execute(
            """
            UPDATE analyzer_connections
            SET status = 'Active', last_activity_at = CURRENT_TIMESTAMP,
                connected_at = CASE WHEN status = 'Inactive' THEN CURRENT_TIMESTAMP ELSE connected_at END,
                disconnected_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (connection_id,),
        )
        conn.commit()


def record_connection_inactive(connection_id: int, detail: str = "disconnected") -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT machine_id, local_ip, local_port, remote_ip, remote_port
            FROM analyzer_connections WHERE id = ? AND status = 'Active'
            """,
            (connection_id,),
        ).fetchone()
        if not row:
            return
        conn.execute(
            """
            UPDATE analyzer_connections
            SET status = 'Inactive', disconnected_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (connection_id,),
        )
        conn.execute(
            """
            INSERT INTO analyzer_connection_events
                (connection_id, machine_id, event_type, local_ip, local_port,
                 remote_ip, remote_port, detail)
            VALUES (?, ?, 'disconnected', ?, ?, ?, ?, ?)
            """,
            (
                connection_id, row["machine_id"], row["local_ip"], row["local_port"],
                row["remote_ip"], row["remote_port"], detail,
            ),
        )
        conn.commit()


def mark_connections_inactive_after_restart() -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT id, machine_id, local_ip, local_port, remote_ip, remote_port
            FROM analyzer_connections WHERE status = 'Active'
            """
        ).fetchall()
        if not rows:
            return
        conn.execute(
            """
            UPDATE analyzer_connections
            SET status = 'Inactive', disconnected_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE status = 'Active'
            """
        )
        conn.executemany(
            """
            INSERT INTO analyzer_connection_events
                (connection_id, machine_id, event_type, local_ip, local_port,
                 remote_ip, remote_port, detail)
            VALUES (?, ?, 'service_restart', ?, ?, ?, ?, ?)
            """,
            [
                (
                    row["id"], row["machine_id"], row["local_ip"], row["local_port"],
                    row["remote_ip"], row["remote_port"], "Service restarted",
                )
                for row in rows
            ],
        )
        conn.commit()


def record_connection_result(connection_id: int, result: str) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        row = conn.execute(
            "SELECT machine_id, local_ip, local_port, remote_ip, remote_port FROM analyzer_connections WHERE id = ?",
            (connection_id,),
        ).fetchone()
        if not row:
            return
        conn.execute(
            """
            UPDATE analyzer_connections
            SET last_communication_result = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (result, connection_id),
        )
        conn.execute(
            """
            INSERT INTO analyzer_connection_events
                (connection_id, machine_id, event_type, local_ip, local_port,
                 remote_ip, remote_port, detail)
            VALUES (?, ?, 'communication_result', ?, ?, ?, ?, ?)
            """,
            (
                connection_id, row["machine_id"], row["local_ip"], row["local_port"],
                row["remote_ip"], row["remote_port"], result,
            ),
        )
        conn.commit()


def expire_connection_if_stale(connection_id: int, timeout_seconds: int = 300) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT machine_id, local_ip, local_port, remote_ip, remote_port
            FROM analyzer_connections
            WHERE id = ? AND status = 'Active'
              AND last_activity_at <= datetime('now', ?)
            """,
            (connection_id, f"-{timeout_seconds} seconds"),
        ).fetchone()
        if not row:
            return
        conn.execute(
            """
            UPDATE analyzer_connections
            SET status = 'Inactive', disconnected_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (connection_id,),
        )
        conn.execute(
            """
            INSERT INTO analyzer_connection_events
                (connection_id, machine_id, event_type, local_ip, local_port,
                 remote_ip, remote_port, detail)
            VALUES (?, ?, 'inactive_timeout', ?, ?, ?, ?, ?)
            """,
            (
                connection_id, row["machine_id"], row["local_ip"], row["local_port"],
                row["remote_ip"], row["remote_port"], "No activity for timeout interval",
            ),
        )
        conn.commit()


def list_connection_events(connection_id: int, limit: int = 20) -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT * FROM analyzer_connection_events
            WHERE connection_id = ?
            ORDER BY datetime(occurred_at) DESC, id DESC LIMIT ?
            """,
            (connection_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]


def load_recent_connection_events(limit: int = 500) -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT id, connection_id, machine_id, event_type, local_ip, local_port,
                   remote_ip, remote_port, detail, occurred_at
            FROM analyzer_connection_events
            ORDER BY datetime(occurred_at) DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def load_pending_connection_events(limit: int = 500) -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT id, connection_id, machine_id, event_type, local_ip, local_port,
                   remote_ip, remote_port, detail, occurred_at
            FROM analyzer_connection_events
            WHERE accountability_synced_at IS NULL
            ORDER BY id
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def mark_connection_events_synced(event_ids: list[int]) -> None:
    if not event_ids:
        return
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.executemany(
            """
            UPDATE analyzer_connection_events
            SET accountability_synced_at = CURRENT_TIMESTAMP,
                accountability_attempt_count = accountability_attempt_count + 1,
                accountability_last_attempt_at = CURRENT_TIMESTAMP,
                accountability_last_error = NULL
            WHERE id = ?
            """,
            [(event_id,) for event_id in event_ids],
        )
        conn.commit()


def note_connection_event_sync_failure(event_ids: list[int], error: str) -> None:
    if not event_ids:
        return
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.executemany(
            """
            UPDATE analyzer_connection_events
            SET accountability_attempt_count = accountability_attempt_count + 1,
                accountability_last_attempt_at = CURRENT_TIMESTAMP,
                accountability_last_error = ?
            WHERE id = ?
            """,
            [(error[:255], event_id) for event_id in event_ids],
        )
        conn.commit()


def set_connection_enabled(connection_id: int, enabled: bool) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.execute(
            "UPDATE analyzer_connections SET enabled = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (1 if enabled else 0, connection_id),
        )
        conn.commit()


def delete_connection(connection_id: int) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.execute("DELETE FROM analyzer_connections WHERE id = ?", (connection_id,))
        conn.commit()


def save_catalog_rows(rows: list[Dict[str, Any]], target: str) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        if target == "machine":
            for row in rows:
                conn.execute(
                    """
                    INSERT INTO machine_test_master (machine_id, test_id, test_type, category, test_name)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(machine_id, test_id)
                    DO UPDATE SET test_type = excluded.test_type, category = excluded.category, test_name = excluded.test_name
                    """,
                    (
                        row["machine_id"],
                        row["test_id"],
                        row.get("test_type", ""),
                        row.get("category", ""),
                        row.get("test_name", ""),
                    ),
                )
        else:
            for row in rows:
                conn.execute(
                    """
                    INSERT INTO lab_test_master (test_id, test_type, category, test_name)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(test_id)
                    DO UPDATE SET test_type = excluded.test_type, category = excluded.category, test_name = excluded.test_name
                    """,
                    (
                        row["test_id"],
                        row.get("test_type", ""),
                        row.get("category", ""),
                        row.get("test_name", ""),
                    ),
                )
        conn.commit()


def load_machine_test_master(user_id: int, machine_id: int) -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT id, machine_id, test_id, test_type, category, test_name
            FROM machine_test_master
            WHERE machine_id = ?
            ORDER BY test_id ASC
            """,
            (machine_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def load_lab_test_master() -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            "SELECT id, test_id, test_type, category, test_name FROM lab_test_master ORDER BY test_id ASC"
        ).fetchall()
        return [dict(row) for row in rows]


def get_or_create_lab_test(test_id: str) -> int:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO lab_test_master (test_id)
            VALUES (?)
            ON CONFLICT(test_id) DO NOTHING
            """,
            (test_id,)
        )
        conn.commit()
        row = conn.execute(
            "SELECT id FROM lab_test_master WHERE test_id = ?",
            (test_id,)
        ).fetchone()
        return int(row["id"])


def save_test_mapping(user_id: int, machine_id: int, machine_test_master_id: int, lab_test_master_id: int) -> int:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        existing = conn.execute(
            """
            SELECT id FROM test_mappings
            WHERE user_id = ? AND machine_id = ? AND machine_test_master_id = ?
            """,
            (user_id, machine_id, machine_test_master_id),
        ).fetchone()
        if existing:
            return int(existing["id"])
        conn.execute(
            """
            INSERT INTO test_mappings (user_id, machine_id, machine_test_master_id, lab_test_master_id)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, machine_id, machine_test_master_id)
            DO UPDATE SET lab_test_master_id = excluded.lab_test_master_id, updated_at = CURRENT_TIMESTAMP
            """,
            (user_id, machine_id, machine_test_master_id, lab_test_master_id),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT id FROM test_mappings
            WHERE user_id = ? AND machine_id = ? AND machine_test_master_id = ?
            """,
            (user_id, machine_id, machine_test_master_id),
        ).fetchone()
        return int(row["id"])


def test_mapping_exists(user_id: int, machine_id: int, machine_test_master_id: int) -> bool:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT 1 FROM test_mappings
            WHERE user_id = ? AND machine_id = ? AND machine_test_master_id = ?
            LIMIT 1
            """,
            (user_id, machine_id, machine_test_master_id),
        ).fetchone()
        return row is not None


def load_test_mappings(user_id: int, machine_id: int) -> list[Dict[str, Any]]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT tm.id, tm.user_id, tm.machine_id, tm.machine_test_master_id, tm.lab_test_master_id,
                   mtt.test_id AS machine_test_id, mtt.test_name AS machine_test_name,
                   ltt.test_id AS lab_test_id, ltt.test_name AS lab_test_name
            FROM test_mappings tm
            JOIN machine_test_master mtt ON mtt.id = tm.machine_test_master_id
            JOIN lab_test_master ltt ON ltt.id = tm.lab_test_master_id
            WHERE tm.user_id = ? AND tm.machine_id = ?
            ORDER BY tm.id DESC
            """,
            (user_id, machine_id),
        ).fetchall()
        return [dict(row) for row in rows]


def delete_test_mapping(mapping_id: int) -> None:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        conn.execute("DELETE FROM test_mappings WHERE id = ?", (mapping_id,))
        conn.commit()


def seed_default_test_mappings(user_id: int, machine_id: int) -> int:
    """Pre-seed standard HORIBA Yumizen CBC test mappings if none exist for this user/machine."""
    init_databases()
    from app.services.piysan_service import DEFAULT_CBC_MACHINE_TO_LAB_MAP
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        existing = conn.execute(
            "SELECT COUNT(*) as cnt FROM test_mappings WHERE user_id = ? AND machine_id = ?",
            (user_id, machine_id),
        ).fetchone()
        if existing and existing["cnt"] > 0:
            return existing["cnt"]

        # Build lookup of machine_test_master: test_id -> id
        m_rows = conn.execute("SELECT id, test_id FROM machine_test_master").fetchall()
        machine_lookup = {r["test_id"].upper(): r["id"] for r in m_rows}

        # Build lookup of lab_test_master: test_id -> id
        l_rows = conn.execute("SELECT id, test_id FROM lab_test_master").fetchall()
        lab_lookup = {r["test_id"]: r["id"] for r in l_rows}

        inserted = 0
        for m_code, l_code in DEFAULT_CBC_MACHINE_TO_LAB_MAP.items():
            m_id = machine_lookup.get(m_code.upper())
            l_id = lab_lookup.get(str(l_code))
            if m_id and l_id:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO test_mappings (user_id, machine_id, machine_test_master_id, lab_test_master_id)
                    VALUES (?, ?, ?, ?)
                    """,
                    (user_id, machine_id, m_id, l_id),
                )
                inserted += 1
        conn.commit()
        return inserted


def load_latest_installation_mapping_lookup() -> Dict[str, str]:
    init_databases()
    with _lock, _connect(MAPPING_DB_PATH) as conn:
        mapping = conn.execute(
            "SELECT user_id, machine_id FROM test_mappings ORDER BY updated_at DESC, id DESC LIMIT 1"
        ).fetchone()
        if not mapping:
            return {}
        rows = conn.execute(
            """
            SELECT mtt.test_id AS machine_test_id, ltt.test_id AS final_json_field
            FROM test_mappings tm
            JOIN machine_test_master mtt ON mtt.id = tm.machine_test_master_id
            JOIN lab_test_master ltt ON ltt.id = tm.lab_test_master_id
            WHERE tm.user_id = ? AND tm.machine_id = ?
            ORDER BY tm.id ASC
            """,
            (int(mapping["user_id"]), int(mapping["machine_id"])),
        ).fetchall()
        lookup: Dict[str, str] = {}
        for row in rows:
            machine_test_id = str(row["machine_test_id"] or "").strip()
            final_json_field = str(row["final_json_field"] or "").strip()
            if machine_test_id and final_json_field:
                lookup[machine_test_id] = final_json_field
        return lookup
