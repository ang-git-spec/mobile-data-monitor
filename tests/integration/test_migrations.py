"""Migration, schema, constraint, and index tests (T026)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from mobile_data_monitor.constants import SCHEMA_VERSION
from mobile_data_monitor.services.migrations import (
    MIGRATIONS,
    MigrationError,
    UnknownSchemaVersion,
    run_migrations,
    user_version,
)
from mobile_data_monitor.services.repository import initialize_database, open_connection

TS = "2026-12-14T16:00:00Z"
TS2 = "2026-12-14T16:10:00Z"


def _table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    return {row[0] for row in rows}


def _insert_connection(connection: sqlite3.Connection, **overrides: object) -> int:
    values: dict[str, object] = {
        "identity_key": "uuid:abc|ssid:Phone",
        "nm_uuid": "abc",
        "ssid": "Phone",
        "bssid": "AA:BB:CC:DD:EE:FF",
        "interface_name": "wlan0",
        "device_type": "wifi",
        "display_name": "Phone hotspot",
        "first_seen_at_utc": TS,
        "last_seen_at_utc": TS,
        "created_at_utc": TS,
        "updated_at_utc": TS,
    }
    values.update(overrides)
    cursor = connection.execute(
        """
        INSERT INTO connections (
            identity_key, nm_uuid, ssid, bssid, interface_name, device_type,
            display_name, first_seen_at_utc, last_seen_at_utc,
            created_at_utc, updated_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        tuple(values.values()),
    )
    connection.commit()
    return int(cursor.lastrowid)


def _insert_session(connection: sqlite3.Connection, **overrides: object) -> int:
    values: dict[str, object] = {
        "connection_id": 1,
        "started_at_utc": TS,
        "ended_at_utc": None,
        "duration_seconds": 0,
        "rx_bytes": 0,
        "tx_bytes": 0,
        "state": "active",
        "recovery_gap_seconds": 0,
        "created_at_utc": TS,
        "updated_at_utc": TS,
    }
    values.update(overrides)
    cursor = connection.execute(
        """
        INSERT INTO sessions (
            connection_id, started_at_utc, ended_at_utc, duration_seconds,
            rx_bytes, tx_bytes, state, recovery_gap_seconds,
            created_at_utc, updated_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        tuple(values.values()),
    )
    connection.commit()
    return int(cursor.lastrowid)


def test_fresh_database_reaches_version_one(tmp_path: Path) -> None:
    path = tmp_path / "data" / "db.sqlite3"
    repository = initialize_database(path)
    try:
        assert user_version(repository.connection) == SCHEMA_VERSION
        assert {
            "connections",
            "app_settings",
            "sessions",
            "session_gaps",
            "session_checkpoints",
            "usage_samples",
            "speed_baselines",
            "speed_drop_events",
            "usage_cycles",
            "alert_rules",
            "alert_events",
        } <= _table_names(repository.connection)
    finally:
        repository.close()
    assert path.exists()
    assert list(path.parent.glob(f"{path.name}.*.bak")) == []


def test_connection_pragmas_are_applied(tmp_path: Path) -> None:
    connection = open_connection(tmp_path / "pragmas.sqlite3")
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 1
    finally:
        connection.close()


def test_database_directory_and_file_modes(tmp_path: Path) -> None:
    import stat

    path = tmp_path / "private" / "db.sqlite3"
    repository = initialize_database(path)
    try:
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        repository.close()


def test_reopening_database_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite3"
    first = open_connection(path)
    assert run_migrations(first, path) == SCHEMA_VERSION
    first.close()

    second = open_connection(path)
    try:
        assert run_migrations(second, path) == SCHEMA_VERSION
        assert user_version(second) == SCHEMA_VERSION
    finally:
        second.close()


def test_backup_is_created_before_migrating_non_empty_database(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    connection = open_connection(path)
    connection.execute("CREATE TABLE legacy (id INTEGER PRIMARY KEY)")
    connection.commit()
    assert user_version(connection) == 0

    run_migrations(connection, path)
    backups = sorted(path.parent.glob(f"{path.name}.*.bak"))
    assert len(backups) == 1

    backup = sqlite3.connect(backups[0])
    try:
        tables = {
            row[0]
            for row in backup.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "legacy" in tables
    finally:
        backup.close()
        connection.close()


def test_failed_migration_rolls_back_and_preserves_version(tmp_path: Path) -> None:
    path = tmp_path / "rollback.sqlite3"
    connection = open_connection(path)
    run_migrations(connection, path)
    broken_catalog = dict(MIGRATIONS)
    broken_catalog[SCHEMA_VERSION + 1] = (
        "CREATE TABLE will_roll_back (id INTEGER)",
        "CREATE TABLE definitely_broken (",
    )
    with pytest.raises(MigrationError):
        run_migrations(connection, path, migrations=broken_catalog)
    assert user_version(connection) == SCHEMA_VERSION
    assert "will_roll_back" not in _table_names(connection)
    connection.close()


def test_unknown_future_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "future.sqlite3"
    connection = open_connection(path)
    run_migrations(connection, path)
    connection.execute("PRAGMA user_version = 99")
    connection.commit()
    with pytest.raises(UnknownSchemaVersion):
        run_migrations(connection, path)
    connection.close()


def test_enum_check_constraints(tmp_path: Path) -> None:
    connection = open_connection(tmp_path / "checks.sqlite3")
    run_migrations(connection, tmp_path / "checks.sqlite3")
    connection_id = _insert_connection(connection)

    with pytest.raises(sqlite3.IntegrityError):
        _insert_connection(connection, identity_key="bad", device_type="bluetooth")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_session(connection, state="paused")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_session(connection, state="active", ended_at_utc=TS2)

    with pytest.raises(sqlite3.IntegrityError):
        _insert_session(
            connection, connection_id=connection_id, state="completed", ended_at_utc=None
        )

    with pytest.raises(sqlite3.IntegrityError):
        _insert_session(connection, connection_id=999)

    connection.close()


def test_partial_unique_open_session_index(tmp_path: Path) -> None:
    path = tmp_path / "open.sqlite3"
    connection = open_connection(path)
    run_migrations(connection, path)
    _insert_connection(connection)
    _insert_session(connection, state="active")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_session(connection, state="active")

    with pytest.raises(sqlite3.IntegrityError):
        _insert_session(connection, state="interrupted")

    # Closing the first session frees the slot.
    connection.execute(
        "UPDATE sessions SET state = 'completed', ended_at_utc = ? WHERE id = 1", (TS2,)
    )
    connection.commit()
    _insert_session(connection, state="interrupted")
    connection.close()


def test_range_checks_for_gaps_samples_cycles_and_alerts(tmp_path: Path) -> None:
    path = tmp_path / "ranges.sqlite3"
    connection = open_connection(path)
    run_migrations(connection, path)
    _insert_connection(connection)
    session_id = _insert_session(connection)

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO session_gaps
                (session_id, kind, started_at_utc, ended_at_utc, duration_seconds)
            VALUES (?, 'unknown', ?, ?, 0)
            """,
            (session_id, TS, TS),
        )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO session_gaps
                (session_id, kind, started_at_utc, ended_at_utc, duration_seconds)
            VALUES (?, 'suspend', ?, ?, 10)
            """,
            (session_id, TS2, TS),
        )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO usage_samples (
                session_id, sampled_at_utc, interval_seconds,
                rx_bytes_cumulative, tx_bytes_cumulative,
                rx_delta_bytes, tx_delta_bytes, down_mbps, up_mbps
            ) VALUES (?, ?, 0, 0, 0, 0, 0, 0, 0)
            """,
            (session_id, TS),
        )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO usage_cycles (id, start_day, anchor_date, updated_at_utc)
            VALUES (1, 32, '2026-12-01', ?)
            """,
            (TS,),
        )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO alert_rules (
                threshold_bytes, period, enabled, created_at_utc, updated_at_utc
            ) VALUES (100, 'year', 1, ?, ?)
            """,
            (TS, TS),
        )

    connection.execute(
        "INSERT INTO usage_cycles (id, start_day, anchor_date, updated_at_utc) VALUES (1, 31, '2026-12-01', ?)",
        (TS,),
    )
    connection.commit()
    connection.close()


def test_usage_sample_uniqueness_and_link_quality_range(tmp_path: Path) -> None:
    path = tmp_path / "samples.sqlite3"
    connection = open_connection(path)
    run_migrations(connection, path)
    _insert_connection(connection)
    session_id = _insert_session(connection)
    insert = """
        INSERT INTO usage_samples (
            session_id, sampled_at_utc, interval_seconds,
            rx_bytes_cumulative, tx_bytes_cumulative,
            rx_delta_bytes, tx_delta_bytes, down_mbps, up_mbps, link_quality
        ) VALUES (?, ?, 60, 1, 1, 1, 1, 1.0, 1.0, ?)
    """
    connection.execute(insert, (session_id, TS, 80))
    connection.commit()
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(insert, (session_id, TS, 80))
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(insert, (session_id, TS2, 101))
    connection.close()


def test_upgrade_from_version_one_defaults_existing_alert_rules_to_total(
    tmp_path: Path,
) -> None:
    path = tmp_path / "upgrade.sqlite3"
    connection = open_connection(path)
    run_migrations(
        connection,
        path,
        migrations={1: MIGRATIONS[1]},
        target_version=1,
    )
    assert user_version(connection) == 1
    connection.execute(
        """
        INSERT INTO alert_rules (threshold_bytes, period, created_at_utc, updated_at_utc)
        VALUES (1000, 'day', ?, ?)
        """,
        (TS, TS),
    )
    connection.commit()

    run_migrations(connection, path)
    assert user_version(connection) == SCHEMA_VERSION
    row = connection.execute(
        "SELECT metric, enabled, threshold_bytes FROM alert_rules"
    ).fetchone()
    assert row["metric"] == "total"
    assert row["enabled"] == 1
    assert row["threshold_bytes"] == 1000
    connection.close()
