"""Forward-only SQLite schema migrations.

Schema version 2 is the canonical schema from ``data-model.md`` (version 2 adds
``alert_rules.metric``). Migrations are applied one
version at a time inside a transaction. Before applying a migration to a non-empty database, a
timestamped copy is made with SQLite's online backup API. Unknown future versions are refused
rather than opened read-write.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Sequence

MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        """
        CREATE TABLE connections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            identity_key TEXT NOT NULL UNIQUE,
            nm_uuid TEXT,
            ssid TEXT,
            bssid TEXT,
            interface_name TEXT,
            device_type TEXT NOT NULL
                CHECK (device_type IN ('wifi','ethernet','other')),
            display_name TEXT NOT NULL,
            first_seen_at_utc TEXT NOT NULL,
            last_seen_at_utc TEXT NOT NULL,
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        )
        """,
        "CREATE INDEX idx_connections_ssid_bssid ON connections(ssid, bssid)",
        "CREATE INDEX idx_connections_nm_uuid ON connections(nm_uuid)",
        """
        CREATE TABLE app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            connection_id INTEGER NOT NULL
                REFERENCES connections(id) ON DELETE RESTRICT,
            started_at_utc TEXT NOT NULL,
            ended_at_utc TEXT,
            duration_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (duration_seconds >= 0),
            rx_bytes INTEGER NOT NULL DEFAULT 0 CHECK (rx_bytes >= 0),
            tx_bytes INTEGER NOT NULL DEFAULT 0 CHECK (tx_bytes >= 0),
            state TEXT NOT NULL
                CHECK (state IN ('active','interrupted','completed','recovered')),
            recovery_gap_seconds INTEGER NOT NULL DEFAULT 0
                CHECK (recovery_gap_seconds >= 0),
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL,
            CHECK (
                (state IN ('active','interrupted') AND ended_at_utc IS NULL)
                OR
                (state IN ('completed','recovered') AND ended_at_utc IS NOT NULL)
            )
        )
        """,
        """
        CREATE UNIQUE INDEX idx_sessions_one_open
            ON sessions((1))
            WHERE state IN ('active','interrupted')
        """,
        "CREATE INDEX idx_sessions_started ON sessions(started_at_utc DESC)",
        "CREATE INDEX idx_sessions_connection_started ON sessions(connection_id, started_at_utc)",
        """
        CREATE TABLE session_gaps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL
                REFERENCES sessions(id) ON DELETE CASCADE,
            kind TEXT NOT NULL
                CHECK (kind IN ('recovery','connection','suspend','counter_reset')),
            started_at_utc TEXT NOT NULL,
            ended_at_utc TEXT NOT NULL,
            duration_seconds INTEGER NOT NULL CHECK (duration_seconds >= 0),
            note TEXT,
            CHECK (ended_at_utc >= started_at_utc)
        )
        """,
        "CREATE INDEX idx_session_gaps_session_started ON session_gaps(session_id, started_at_utc)",
        """
        CREATE TABLE session_checkpoints (
            session_id INTEGER PRIMARY KEY
                REFERENCES sessions(id) ON DELETE CASCADE,
            checked_at_utc TEXT NOT NULL,
            duration_seconds INTEGER NOT NULL CHECK (duration_seconds >= 0),
            rx_bytes INTEGER NOT NULL CHECK (rx_bytes >= 0),
            tx_bytes INTEGER NOT NULL CHECK (tx_bytes >= 0),
            last_sample_at_utc TEXT,
            down_mbps_60s REAL,
            up_mbps_60s REAL,
            link_quality INTEGER CHECK (link_quality BETWEEN 0 AND 100),
            connection_available INTEGER NOT NULL
                CHECK (connection_available IN (0,1))
        )
        """,
        """
        CREATE TABLE usage_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL
                REFERENCES sessions(id) ON DELETE CASCADE,
            sampled_at_utc TEXT NOT NULL,
            interval_seconds INTEGER NOT NULL CHECK (interval_seconds > 0),
            rx_bytes_cumulative INTEGER NOT NULL CHECK (rx_bytes_cumulative >= 0),
            tx_bytes_cumulative INTEGER NOT NULL CHECK (tx_bytes_cumulative >= 0),
            rx_delta_bytes INTEGER NOT NULL CHECK (rx_delta_bytes >= 0),
            tx_delta_bytes INTEGER NOT NULL CHECK (tx_delta_bytes >= 0),
            down_mbps REAL NOT NULL CHECK (down_mbps >= 0),
            up_mbps REAL NOT NULL CHECK (up_mbps >= 0),
            link_quality INTEGER CHECK (link_quality BETWEEN 0 AND 100),
            UNIQUE (session_id, sampled_at_utc)
        )
        """,
        "CREATE INDEX idx_usage_samples_sampled_at ON usage_samples(sampled_at_utc)",
        """
        CREATE TABLE speed_baselines (
            connection_id INTEGER NOT NULL
                REFERENCES connections(id) ON DELETE CASCADE,
            direction TEXT NOT NULL CHECK (direction IN ('down','up')),
            mbps REAL NOT NULL CHECK (mbps > 0),
            observation_seconds INTEGER NOT NULL CHECK (observation_seconds >= 600),
            sample_count INTEGER NOT NULL CHECK (sample_count > 0),
            established_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL,
            PRIMARY KEY (connection_id, direction)
        )
        """,
        """
        CREATE TABLE speed_drop_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL
                REFERENCES sessions(id) ON DELETE CASCADE,
            connection_id INTEGER NOT NULL
                REFERENCES connections(id) ON DELETE RESTRICT,
            direction TEXT NOT NULL CHECK (direction IN ('down','up')),
            started_at_utc TEXT NOT NULL,
            ended_at_utc TEXT,
            observed_mbps REAL NOT NULL CHECK (observed_mbps >= 0),
            baseline_mbps REAL NOT NULL CHECK (baseline_mbps > 0),
            cycle_usage_bytes INTEGER NOT NULL CHECK (cycle_usage_bytes >= 0),
            link_quality INTEGER CHECK (link_quality BETWEEN 0 AND 100),
            status TEXT NOT NULL DEFAULT 'suspected'
                CHECK (status = 'suspected'),
            notified_at_utc TEXT,
            created_at_utc TEXT NOT NULL
        )
        """,
        "CREATE INDEX idx_speed_drops_connection_started ON speed_drop_events(connection_id, started_at_utc)",
        "CREATE INDEX idx_speed_drops_session_started ON speed_drop_events(session_id, started_at_utc)",
        """
        CREATE TABLE usage_cycles (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            start_day INTEGER NOT NULL DEFAULT 1
                CHECK (start_day BETWEEN 1 AND 31),
            anchor_date TEXT NOT NULL,
            reset_at_utc TEXT,
            updated_at_utc TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE alert_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            threshold_bytes INTEGER NOT NULL CHECK (threshold_bytes > 0),
            period TEXT NOT NULL
                CHECK (period IN ('session','day','week','month')),
            enabled INTEGER NOT NULL DEFAULT 1
                CHECK (enabled IN (0,1)),
            last_notified_period_key TEXT,
            created_at_utc TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE alert_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER NOT NULL
                REFERENCES alert_rules(id) ON DELETE CASCADE,
            fired_at_utc TEXT NOT NULL,
            period_key TEXT NOT NULL,
            usage_bytes INTEGER NOT NULL CHECK (usage_bytes >= 0),
            UNIQUE (rule_id, period_key)
        )
        """,
    ),
    2: (
        """
        ALTER TABLE alert_rules
        ADD COLUMN metric TEXT NOT NULL DEFAULT 'total'
            CHECK (metric IN ('total','download','upload'))
        """,
    ),
}


class MigrationError(RuntimeError):
    """Base class for migration failures."""


class UnknownSchemaVersion(MigrationError):
    """Raised when the database was written by a newer application version."""


def user_version(connection: sqlite3.Connection) -> int:
    """Return the database's ``PRAGMA user_version``."""
    row = connection.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row else 0


def _database_is_non_empty(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        """
        SELECT COUNT(*) FROM sqlite_master
        WHERE name NOT LIKE 'sqlite_%'
        """
    ).fetchone()
    return bool(row and int(row[0]) > 0)


def backup_database(
    connection: sqlite3.Connection, db_path: str | os.PathLike[str]
) -> Path:
    """Copy the live database to a timestamped sibling file and return its path."""
    path = Path(db_path)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = path.with_name(f"{path.name}.{timestamp}.bak")
    destination = sqlite3.connect(backup_path)
    try:
        connection.backup(destination)
    finally:
        destination.close()
    try:
        os.chmod(backup_path, 0o600)
    except OSError:  # pragma: no cover - best-effort hardening
        pass
    return backup_path


def run_migrations(
    connection: sqlite3.Connection,
    db_path: str | os.PathLike[str] | None = None,
    migrations: Mapping[int, Sequence[str]] | None = None,
    target_version: int | None = None,
) -> int:
    """Apply pending migrations and return the resulting schema version.

    Each version is applied in its own transaction. On failure the partial version is rolled
    back and the original exception is re-raised, leaving ``user_version`` unchanged.
    """
    catalog = MIGRATIONS if migrations is None else migrations
    if not catalog:
        return user_version(connection)
    target = max(catalog) if target_version is None else target_version
    current = user_version(connection)
    if current > target:
        raise UnknownSchemaVersion(
            f"Database schema version {current} is newer than supported version {target}."
        )
    if current == target:
        return current

    if db_path is not None and _database_is_non_empty(connection):
        backup_database(connection, db_path)

    for version in sorted(v for v in catalog if current < v <= target):
        statements = catalog[version]
        try:
            connection.execute("BEGIN IMMEDIATE")
            for statement in statements:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {int(version)}")
            connection.commit()
        except sqlite3.Error as exc:
            connection.rollback()
            raise MigrationError(
                f"Migration to schema version {version} failed: {exc}"
            ) from exc
    return user_version(connection)


__all__ = [
    "MIGRATIONS",
    "MigrationError",
    "UnknownSchemaVersion",
    "user_version",
    "backup_database",
    "run_migrations",
]
