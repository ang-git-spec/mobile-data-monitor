"""Delete-all-local-data action clears only the application database (T140)."""

from __future__ import annotations

from pathlib import Path

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import AlertRule, AppSetting, UsageSample
from mobile_data_monitor.services.repository import initialize_database

APPLICATION_TABLES = (
    "connections",
    "sessions",
    "session_gaps",
    "session_checkpoints",
    "usage_samples",
    "speed_baselines",
    "speed_drop_events",
    "usage_cycles",
    "alert_rules",
    "alert_events",
    "app_settings",
)


def _table_count(repository, table: str) -> int:
    row = repository.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    return int(row[0])


def test_delete_all_data_clears_every_application_table_only(
    tmp_database_path,
) -> None:
    repository = initialize_database(tmp_database_path)
    sibling = tmp_database_path.parent.parent / "unrelated-user-file.txt"
    sibling.write_text("keep me", encoding="utf-8")
    try:
        connection = repository.insert_connection(make_connection(id=None))
        session = repository.insert_session(
            make_session(id=None, connection_id=connection.id, state="completed")
        )
        repository.insert_usage_sample(
            UsageSample(
                session_id=session.id,
                sampled_at_utc="2026-12-14T16:05:00Z",
                interval_seconds=60,
                rx_bytes_cumulative=1_000,
                tx_bytes_cumulative=200,
                rx_delta_bytes=1_000,
                tx_delta_bytes=200,
                down_mbps=1.0,
                up_mbps=0.2,
            )
        )
        repository.insert_alert_rule(
            AlertRule(
                threshold_bytes=1_000,
                period="day",
                created_at_utc="2026-12-14T16:00:00Z",
                updated_at_utc="2026-12-14T16:00:00Z",
            )
        )
        repository.set_setting("designated_connection_id", "1", "2026-12-14T16:00:00Z")
        assert repository.count_sessions() == 1

        deleted = repository.delete_all_data()
        assert deleted["sessions"] == 1
        for table in APPLICATION_TABLES:
            assert _table_count(repository, table) == 0, table

        # The schema and the database file survive, and nothing outside was touched.
        assert repository.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='sessions'"
        ).fetchone() is not None
        assert Path(tmp_database_path).exists()
        assert sibling.read_text(encoding="utf-8") == "keep me"

        # The database remains usable after a full wipe.
        repository.insert_connection(make_connection(id=None))
        assert repository.count_sessions() == 0
        assert len(repository.list_connections()) == 1
    finally:
        repository.close()
