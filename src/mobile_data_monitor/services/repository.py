"""SQLite connection factory, pragmas, row mappers, and repository operations.

Only this module knows the SQL schema. Domain objects are passed in and out so callers never
depend on ``sqlite3.Row``. The database is the sole persistent store and is confined to the
application's XDG data directory.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from ..constants import (
    SETTING_DESIGNATED_CONNECTION_ID,
    default_database_path,
)
from ..domain.models import (
    AlertEvent,
    AlertRule,
    AppSetting,
    Connection,
    Session,
    SessionCheckpoint,
    SessionGap,
    SpeedBaseline,
    SpeedDropEvent,
    UsageCycle,
    UsageSample,
)
from .migrations import run_migrations


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO 8601 string ending in ``Z``."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _is_memory_path(path: str | os.PathLike[str]) -> bool:
    return str(path) == ":memory:"


def open_connection(path: str | os.PathLike[str] | None = None) -> sqlite3.Connection:
    """Open a configured SQLite connection, creating the data directory if needed."""
    target = default_database_path() if path is None else Path(path)
    if not _is_memory_path(target):
        target = Path(target)
        directory = target.parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:  # pragma: no cover - best-effort hardening
            pass
        connection = sqlite3.connect(str(target))
    else:
        connection = sqlite3.connect(":memory:")

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA synchronous = NORMAL")

    if not _is_memory_path(target):
        try:
            os.chmod(target, 0o600)
        except OSError:  # pragma: no cover - best-effort hardening
            pass
    return connection


class Repository:
    """Thin, explicit SQLite repository for every persisted entity."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    # -- lifecycle -----------------------------------------------------

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self.connection.close()

    def __enter__(self) -> "Repository":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def execute(self, sql: str, parameters: Sequence[object] = ()) -> sqlite3.Cursor:
        """Execute a statement and return the cursor (used by tests and migrations)."""
        return self.connection.execute(sql, parameters)

    # -- connections ---------------------------------------------------

    def insert_connection(self, item: Connection) -> Connection:
        """Insert a connection and set its generated identifier."""
        cursor = self.connection.execute(
            """
            INSERT INTO connections (
                identity_key, nm_uuid, ssid, bssid, interface_name,
                device_type, display_name, first_seen_at_utc, last_seen_at_utc,
                created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.identity_key,
                item.nm_uuid,
                item.ssid,
                item.bssid,
                item.interface_name,
                item.device_type,
                item.display_name,
                item.first_seen_at_utc,
                item.last_seen_at_utc,
                item.created_at_utc,
                item.updated_at_utc,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def get_connection(self, connection_id: int) -> Connection | None:
        """Return one connection by identifier, or None."""
        row = self.connection.execute(
            "SELECT * FROM connections WHERE id = ?", (connection_id,)
        ).fetchone()
        return _connection_from_row(row) if row else None

    def get_connection_by_identity(self, identity_key: str) -> Connection | None:
        """Return one connection by normalized identity key, or None."""
        row = self.connection.execute(
            "SELECT * FROM connections WHERE identity_key = ?", (identity_key,)
        ).fetchone()
        return _connection_from_row(row) if row else None

    def list_connections(self) -> list[Connection]:
        """Return all known connections ordered by display name."""
        rows = self.connection.execute(
            "SELECT * FROM connections ORDER BY display_name COLLATE NOCASE, id"
        ).fetchall()
        return [_connection_from_row(row) for row in rows]

    def update_connection(self, item: Connection) -> Connection:
        """Update a connection row; its identifier must be set."""
        if item.id is None:
            raise ValueError("connection id is required for update")
        self.connection.execute(
            """
            UPDATE connections SET
                identity_key = ?, nm_uuid = ?, ssid = ?, bssid = ?,
                interface_name = ?, device_type = ?, display_name = ?,
                first_seen_at_utc = ?, last_seen_at_utc = ?,
                created_at_utc = ?, updated_at_utc = ?
            WHERE id = ?
            """,
            (
                item.identity_key,
                item.nm_uuid,
                item.ssid,
                item.bssid,
                item.interface_name,
                item.device_type,
                item.display_name,
                item.first_seen_at_utc,
                item.last_seen_at_utc,
                item.created_at_utc,
                item.updated_at_utc,
                item.id,
            ),
        )
        self.connection.commit()
        return item

    def delete_connection(self, connection_id: int) -> bool:
        """Delete a connection; RESTRICT preserves sessions that reference it."""
        cursor = self.connection.execute(
            "DELETE FROM connections WHERE id = ?", (connection_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    # -- sessions ------------------------------------------------------

    def insert_session(self, item: Session) -> Session:
        """Insert a session and set its generated identifier."""
        cursor = self.connection.execute(
            """
            INSERT INTO sessions (
                connection_id, started_at_utc, ended_at_utc, duration_seconds,
                rx_bytes, tx_bytes, state, recovery_gap_seconds,
                created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.connection_id,
                item.started_at_utc,
                item.ended_at_utc,
                item.duration_seconds,
                item.rx_bytes,
                item.tx_bytes,
                item.state,
                item.recovery_gap_seconds,
                item.created_at_utc,
                item.updated_at_utc,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def get_session(self, session_id: int) -> Session | None:
        """Return one session by identifier, or None."""
        row = self.connection.execute(
            "SELECT * FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        return _session_from_row(row) if row else None

    def get_open_session(self) -> Session | None:
        """Return the single active or interrupted session, if any."""
        row = self.connection.execute(
            "SELECT * FROM sessions WHERE state IN ('active','interrupted') LIMIT 1"
        ).fetchone()
        return _session_from_row(row) if row else None

    def list_sessions(self, limit: int = 100, offset: int = 0) -> list[Session]:
        """Return sessions newest-first using bounded pagination."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        if offset < 0:
            raise ValueError("offset must be non-negative")
        rows = self.connection.execute(
            """
            SELECT * FROM sessions
            ORDER BY started_at_utc DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        return [_session_from_row(row) for row in rows]

    def count_sessions(self) -> int:
        """Return the total number of sessions."""
        row = self.connection.execute("SELECT COUNT(*) FROM sessions").fetchone()
        return int(row[0]) if row else 0

    def update_session(self, item: Session) -> Session:
        """Update mutable session fields."""
        if item.id is None:
            raise ValueError("session id is required for update")
        self.connection.execute(
            """
            UPDATE sessions SET
                connection_id = ?, started_at_utc = ?, ended_at_utc = ?,
                duration_seconds = ?, rx_bytes = ?, tx_bytes = ?,
                state = ?, recovery_gap_seconds = ?,
                created_at_utc = ?, updated_at_utc = ?
            WHERE id = ?
            """,
            (
                item.connection_id,
                item.started_at_utc,
                item.ended_at_utc,
                item.duration_seconds,
                item.rx_bytes,
                item.tx_bytes,
                item.state,
                item.recovery_gap_seconds,
                item.created_at_utc,
                item.updated_at_utc,
                item.id,
            ),
        )
        self.connection.commit()
        return item

    def delete_session(self, session_id: int) -> bool:
        """Delete a session and cascade to its samples, gaps, checkpoint, and drops."""
        cursor = self.connection.execute(
            "DELETE FROM sessions WHERE id = ?", (session_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    # -- samples -------------------------------------------------------

    def insert_usage_sample(self, item: UsageSample) -> UsageSample:
        """Insert one persisted usage sample."""
        cursor = self.connection.execute(
            """
            INSERT INTO usage_samples (
                session_id, sampled_at_utc, interval_seconds,
                rx_bytes_cumulative, tx_bytes_cumulative,
                rx_delta_bytes, tx_delta_bytes, down_mbps, up_mbps, link_quality
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.session_id,
                item.sampled_at_utc,
                item.interval_seconds,
                item.rx_bytes_cumulative,
                item.tx_bytes_cumulative,
                item.rx_delta_bytes,
                item.tx_delta_bytes,
                item.down_mbps,
                item.up_mbps,
                item.link_quality,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def list_usage_samples(self, session_id: int) -> list[UsageSample]:
        """Return a session's samples in chronological order."""
        rows = self.connection.execute(
            "SELECT * FROM usage_samples WHERE session_id = ? ORDER BY sampled_at_utc, id",
            (session_id,),
        ).fetchall()
        return [_usage_sample_from_row(row) for row in rows]

    def count_usage_samples(self, session_id: int) -> int:
        """Return how many samples a session has."""
        row = self.connection.execute(
            "SELECT COUNT(*) FROM usage_samples WHERE session_id = ?", (session_id,)
        ).fetchone()
        return int(row[0]) if row else 0

    # -- checkpoints ---------------------------------------------------

    def upsert_checkpoint(self, item: SessionCheckpoint) -> SessionCheckpoint:
        """Insert or replace the single checkpoint for a session."""
        self.connection.execute(
            """
            INSERT INTO session_checkpoints (
                session_id, checked_at_utc, duration_seconds, rx_bytes, tx_bytes,
                last_sample_at_utc, down_mbps_60s, up_mbps_60s,
                link_quality, connection_available
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                checked_at_utc = excluded.checked_at_utc,
                duration_seconds = excluded.duration_seconds,
                rx_bytes = excluded.rx_bytes,
                tx_bytes = excluded.tx_bytes,
                last_sample_at_utc = excluded.last_sample_at_utc,
                down_mbps_60s = excluded.down_mbps_60s,
                up_mbps_60s = excluded.up_mbps_60s,
                link_quality = excluded.link_quality,
                connection_available = excluded.connection_available
            """,
            (
                item.session_id,
                item.checked_at_utc,
                item.duration_seconds,
                item.rx_bytes,
                item.tx_bytes,
                item.last_sample_at_utc,
                item.down_mbps_60s,
                item.up_mbps_60s,
                item.link_quality,
                1 if item.connection_available else 0,
            ),
        )
        self.connection.commit()
        return item

    def get_checkpoint(self, session_id: int) -> SessionCheckpoint | None:
        """Return a session's checkpoint, or None."""
        row = self.connection.execute(
            "SELECT * FROM session_checkpoints WHERE session_id = ?", (session_id,)
        ).fetchone()
        return _checkpoint_from_row(row) if row else None

    def delete_checkpoint(self, session_id: int) -> bool:
        """Delete a session's checkpoint."""
        cursor = self.connection.execute(
            "DELETE FROM session_checkpoints WHERE session_id = ?", (session_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    # -- gaps ----------------------------------------------------------

    def insert_gap(self, item: SessionGap) -> SessionGap:
        """Insert a visible measurement gap."""
        cursor = self.connection.execute(
            """
            INSERT INTO session_gaps (
                session_id, kind, started_at_utc, ended_at_utc,
                duration_seconds, note
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                item.session_id,
                item.kind,
                item.started_at_utc,
                item.ended_at_utc,
                item.duration_seconds,
                item.note,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def list_gaps(self, session_id: int) -> list[SessionGap]:
        """Return a session's gaps in chronological order."""
        rows = self.connection.execute(
            "SELECT * FROM session_gaps WHERE session_id = ? ORDER BY started_at_utc, id",
            (session_id,),
        ).fetchall()
        return [_gap_from_row(row) for row in rows]

    # -- baselines -----------------------------------------------------

    def upsert_baseline(self, item: SpeedBaseline) -> SpeedBaseline:
        """Insert or replace a connection/direction baseline."""
        self.connection.execute(
            """
            INSERT INTO speed_baselines (
                connection_id, direction, mbps, observation_seconds,
                sample_count, established_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(connection_id, direction) DO UPDATE SET
                mbps = excluded.mbps,
                observation_seconds = excluded.observation_seconds,
                sample_count = excluded.sample_count,
                established_at_utc = excluded.established_at_utc,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                item.connection_id,
                item.direction,
                item.mbps,
                item.observation_seconds,
                item.sample_count,
                item.established_at_utc,
                item.updated_at_utc,
            ),
        )
        self.connection.commit()
        return item

    def get_baseline(self, connection_id: int, direction: str) -> SpeedBaseline | None:
        """Return one baseline, or None."""
        row = self.connection.execute(
            "SELECT * FROM speed_baselines WHERE connection_id = ? AND direction = ?",
            (connection_id, direction),
        ).fetchone()
        return _baseline_from_row(row) if row else None

    # -- speed drop events --------------------------------------------

    def insert_speed_drop(self, item: SpeedDropEvent) -> SpeedDropEvent:
        """Insert a suspected speed drop."""
        cursor = self.connection.execute(
            """
            INSERT INTO speed_drop_events (
                session_id, connection_id, direction, started_at_utc, ended_at_utc,
                observed_mbps, baseline_mbps, cycle_usage_bytes, link_quality,
                status, notified_at_utc, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.session_id,
                item.connection_id,
                item.direction,
                item.started_at_utc,
                item.ended_at_utc,
                item.observed_mbps,
                item.baseline_mbps,
                item.cycle_usage_bytes,
                item.link_quality,
                item.status,
                item.notified_at_utc,
                item.created_at_utc,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def get_speed_drop(self, event_id: int) -> SpeedDropEvent | None:
        """Return a suspected speed drop by identifier."""
        row = self.connection.execute(
            "SELECT * FROM speed_drop_events WHERE id = ?", (event_id,)
        ).fetchone()
        return _drop_from_row(row) if row else None

    def list_speed_drops(
        self, session_id: int | None = None, connection_id: int | None = None
    ) -> list[SpeedDropEvent]:
        """Return suspected drops filtered by session and/or connection."""
        clauses: list[str] = []
        parameters: list[object] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            parameters.append(session_id)
        if connection_id is not None:
            clauses.append("connection_id = ?")
            parameters.append(connection_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.connection.execute(
            f"SELECT * FROM speed_drop_events {where} ORDER BY started_at_utc, id",
            parameters,
        ).fetchall()
        return [_drop_from_row(row) for row in rows]

    def update_speed_drop(self, item: SpeedDropEvent) -> SpeedDropEvent:
        """Update a suspected speed drop."""
        if item.id is None:
            raise ValueError("speed drop id is required for update")
        self.connection.execute(
            """
            UPDATE speed_drop_events SET
                session_id = ?, connection_id = ?, direction = ?,
                started_at_utc = ?, ended_at_utc = ?, observed_mbps = ?,
                baseline_mbps = ?, cycle_usage_bytes = ?, link_quality = ?,
                status = ?, notified_at_utc = ?, created_at_utc = ?
            WHERE id = ?
            """,
            (
                item.session_id,
                item.connection_id,
                item.direction,
                item.started_at_utc,
                item.ended_at_utc,
                item.observed_mbps,
                item.baseline_mbps,
                item.cycle_usage_bytes,
                item.link_quality,
                item.status,
                item.notified_at_utc,
                item.created_at_utc,
                item.id,
            ),
        )
        self.connection.commit()
        return item

    # -- usage cycles --------------------------------------------------

    def upsert_usage_cycle(self, item: UsageCycle) -> UsageCycle:
        """Insert or replace the singleton usage cycle."""
        self.connection.execute(
            """
            INSERT INTO usage_cycles (
                id, start_day, anchor_date, reset_at_utc, updated_at_utc
            ) VALUES (1, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                start_day = excluded.start_day,
                anchor_date = excluded.anchor_date,
                reset_at_utc = excluded.reset_at_utc,
                updated_at_utc = excluded.updated_at_utc
            """,
            (item.start_day, item.anchor_date, item.reset_at_utc, item.updated_at_utc),
        )
        self.connection.commit()
        return item

    def get_usage_cycle(self) -> UsageCycle | None:
        """Return the singleton usage cycle, or None."""
        row = self.connection.execute(
            "SELECT * FROM usage_cycles WHERE id = 1"
        ).fetchone()
        return _cycle_from_row(row) if row else None

    # -- alert rules and events ---------------------------------------

    def insert_alert_rule(self, item: AlertRule) -> AlertRule:
        """Insert an alert rule and set its identifier."""
        cursor = self.connection.execute(
            """
            INSERT INTO alert_rules (
                threshold_bytes, period, enabled, last_notified_period_key,
                created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                item.threshold_bytes,
                item.period,
                item.enabled,
                item.last_notified_period_key,
                item.created_at_utc,
                item.updated_at_utc,
            ),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def get_alert_rule(self, rule_id: int) -> AlertRule | None:
        """Return one alert rule, or None."""
        row = self.connection.execute(
            "SELECT * FROM alert_rules WHERE id = ?", (rule_id,)
        ).fetchone()
        return _alert_rule_from_row(row) if row else None

    def list_alert_rules(self) -> list[AlertRule]:
        """Return all alert rules ordered by identifier."""
        rows = self.connection.execute(
            "SELECT * FROM alert_rules ORDER BY id"
        ).fetchall()
        return [_alert_rule_from_row(row) for row in rows]

    def update_alert_rule(self, item: AlertRule) -> AlertRule:
        """Update an alert rule."""
        if item.id is None:
            raise ValueError("alert rule id is required for update")
        self.connection.execute(
            """
            UPDATE alert_rules SET
                threshold_bytes = ?, period = ?, enabled = ?,
                last_notified_period_key = ?, created_at_utc = ?, updated_at_utc = ?
            WHERE id = ?
            """,
            (
                item.threshold_bytes,
                item.period,
                item.enabled,
                item.last_notified_period_key,
                item.created_at_utc,
                item.updated_at_utc,
                item.id,
            ),
        )
        self.connection.commit()
        return item

    def delete_alert_rule(self, rule_id: int) -> bool:
        """Delete an alert rule and cascade to its events."""
        cursor = self.connection.execute(
            "DELETE FROM alert_rules WHERE id = ?", (rule_id,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def insert_alert_event(self, item: AlertEvent) -> AlertEvent:
        """Insert an alert event; uniqueness is enforced by the schema."""
        cursor = self.connection.execute(
            """
            INSERT INTO alert_events (rule_id, fired_at_utc, period_key, usage_bytes)
            VALUES (?, ?, ?, ?)
            """,
            (item.rule_id, item.fired_at_utc, item.period_key, item.usage_bytes),
        )
        self.connection.commit()
        item.id = int(cursor.lastrowid)
        return item

    def list_alert_events(self, rule_id: int | None = None) -> list[AlertEvent]:
        """Return alert events, optionally filtered by rule."""
        if rule_id is None:
            rows = self.connection.execute(
                "SELECT * FROM alert_events ORDER BY fired_at_utc, id"
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM alert_events WHERE rule_id = ? ORDER BY fired_at_utc, id",
                (rule_id,),
            ).fetchall()
        return [_alert_event_from_row(row) for row in rows]

    # -- app settings --------------------------------------------------

    def set_setting(self, key: str, value: str, updated_at_utc: str | None = None) -> AppSetting:
        """Insert or update one key/value setting."""
        timestamp = updated_at_utc or utc_now_iso()
        self.connection.execute(
            """
            INSERT INTO app_settings (key, value, updated_at_utc)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at_utc = excluded.updated_at_utc
            """,
            (key, value, timestamp),
        )
        self.connection.commit()
        return AppSetting(key=key, value=value, updated_at_utc=timestamp)

    def get_setting(self, key: str) -> AppSetting | None:
        """Return one setting, or None."""
        row = self.connection.execute(
            "SELECT * FROM app_settings WHERE key = ?", (key,)
        ).fetchone()
        return _setting_from_row(row) if row else None

    def get_setting_value(self, key: str) -> str | None:
        """Return one setting's value, or None."""
        setting = self.get_setting(key)
        return setting.value if setting else None

    def list_settings(self) -> list[AppSetting]:
        """Return all settings ordered by key."""
        rows = self.connection.execute(
            "SELECT * FROM app_settings ORDER BY key"
        ).fetchall()
        return [_setting_from_row(row) for row in rows]

    def delete_setting(self, key: str) -> bool:
        """Delete one setting."""
        cursor = self.connection.execute(
            "DELETE FROM app_settings WHERE key = ?", (key,)
        )
        self.connection.commit()
        return cursor.rowcount > 0

    # -- hotspot designation ------------------------------------------

    def set_designated_connection(self, connection_id: int) -> AppSetting:
        """Persist the user's explicit hotspot designation."""
        if self.get_connection(connection_id) is None:
            raise ValueError(f"connection {connection_id} does not exist")
        return self.set_setting(SETTING_DESIGNATED_CONNECTION_ID, str(connection_id))

    def get_designated_connection(self) -> Connection | None:
        """Return the persisted designated connection, or None if unset/stale."""
        value = self.get_setting_value(SETTING_DESIGNATED_CONNECTION_ID)
        if value is None:
            return None
        try:
            connection_id = int(value)
        except ValueError:
            return None
        return self.get_connection(connection_id)

    def clear_designated_connection(self) -> bool:
        """Remove the persisted hotspot designation."""
        return self.delete_setting(SETTING_DESIGNATED_CONNECTION_ID)


def initialize_database(
    path: str | os.PathLike[str] | None = None,
) -> Repository:
    """Open the database, apply migrations, and return a repository."""
    target = default_database_path() if path is None else path
    connection = open_connection(target)
    try:
        run_migrations(connection, None if _is_memory_path(target) else target)
    except Exception:
        connection.close()
        raise
    return Repository(connection)


# -- row mappers -------------------------------------------------------


def _connection_from_row(row: sqlite3.Row) -> Connection:
    return Connection(
        id=row["id"],
        identity_key=row["identity_key"],
        nm_uuid=row["nm_uuid"],
        ssid=row["ssid"],
        bssid=row["bssid"],
        interface_name=row["interface_name"],
        device_type=row["device_type"],
        display_name=row["display_name"],
        first_seen_at_utc=row["first_seen_at_utc"],
        last_seen_at_utc=row["last_seen_at_utc"],
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _session_from_row(row: sqlite3.Row) -> Session:
    return Session(
        id=row["id"],
        connection_id=row["connection_id"],
        started_at_utc=row["started_at_utc"],
        ended_at_utc=row["ended_at_utc"],
        duration_seconds=row["duration_seconds"],
        rx_bytes=row["rx_bytes"],
        tx_bytes=row["tx_bytes"],
        state=row["state"],
        recovery_gap_seconds=row["recovery_gap_seconds"],
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _gap_from_row(row: sqlite3.Row) -> SessionGap:
    return SessionGap(
        id=row["id"],
        session_id=row["session_id"],
        kind=row["kind"],
        started_at_utc=row["started_at_utc"],
        ended_at_utc=row["ended_at_utc"],
        duration_seconds=row["duration_seconds"],
        note=row["note"],
    )


def _checkpoint_from_row(row: sqlite3.Row) -> SessionCheckpoint:
    return SessionCheckpoint(
        session_id=row["session_id"],
        checked_at_utc=row["checked_at_utc"],
        duration_seconds=row["duration_seconds"],
        rx_bytes=row["rx_bytes"],
        tx_bytes=row["tx_bytes"],
        last_sample_at_utc=row["last_sample_at_utc"],
        down_mbps_60s=row["down_mbps_60s"],
        up_mbps_60s=row["up_mbps_60s"],
        link_quality=row["link_quality"],
        connection_available=bool(row["connection_available"]),
    )


def _usage_sample_from_row(row: sqlite3.Row) -> UsageSample:
    return UsageSample(
        id=row["id"],
        session_id=row["session_id"],
        sampled_at_utc=row["sampled_at_utc"],
        interval_seconds=row["interval_seconds"],
        rx_bytes_cumulative=row["rx_bytes_cumulative"],
        tx_bytes_cumulative=row["tx_bytes_cumulative"],
        rx_delta_bytes=row["rx_delta_bytes"],
        tx_delta_bytes=row["tx_delta_bytes"],
        down_mbps=row["down_mbps"],
        up_mbps=row["up_mbps"],
        link_quality=row["link_quality"],
    )


def _baseline_from_row(row: sqlite3.Row) -> SpeedBaseline:
    return SpeedBaseline(
        connection_id=row["connection_id"],
        direction=row["direction"],
        mbps=row["mbps"],
        observation_seconds=row["observation_seconds"],
        sample_count=row["sample_count"],
        established_at_utc=row["established_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _drop_from_row(row: sqlite3.Row) -> SpeedDropEvent:
    return SpeedDropEvent(
        id=row["id"],
        session_id=row["session_id"],
        connection_id=row["connection_id"],
        direction=row["direction"],
        started_at_utc=row["started_at_utc"],
        ended_at_utc=row["ended_at_utc"],
        observed_mbps=row["observed_mbps"],
        baseline_mbps=row["baseline_mbps"],
        cycle_usage_bytes=row["cycle_usage_bytes"],
        link_quality=row["link_quality"],
        status=row["status"],
        notified_at_utc=row["notified_at_utc"],
        created_at_utc=row["created_at_utc"],
    )


def _cycle_from_row(row: sqlite3.Row) -> UsageCycle:
    return UsageCycle(
        id=row["id"],
        start_day=row["start_day"],
        anchor_date=row["anchor_date"],
        reset_at_utc=row["reset_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _alert_rule_from_row(row: sqlite3.Row) -> AlertRule:
    return AlertRule(
        id=row["id"],
        threshold_bytes=row["threshold_bytes"],
        period=row["period"],
        enabled=row["enabled"],
        last_notified_period_key=row["last_notified_period_key"],
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


def _alert_event_from_row(row: sqlite3.Row) -> AlertEvent:
    return AlertEvent(
        id=row["id"],
        rule_id=row["rule_id"],
        fired_at_utc=row["fired_at_utc"],
        period_key=row["period_key"],
        usage_bytes=row["usage_bytes"],
    )


def _setting_from_row(row: sqlite3.Row) -> AppSetting:
    return AppSetting(
        key=row["key"], value=row["value"], updated_at_utc=row["updated_at_utc"]
    )


__all__ = [
    "Repository",
    "open_connection",
    "initialize_database",
    "utc_now_iso",
]
