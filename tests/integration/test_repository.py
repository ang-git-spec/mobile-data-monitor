"""Repository CRUD, constraint, cascade, and designation tests (T027)."""

from __future__ import annotations

import sqlite3

import pytest

from mobile_data_monitor.domain.models import (
    AlertEvent,
    AlertRule,
    SessionCheckpoint,
    SessionGap,
    SpeedBaseline,
    SpeedDropEvent,
    UsageCycle,
    UsageSample,
)
from fakes import FIXED_TS, FIXED_TS_LATER, make_connection, make_session


def test_connection_round_trip_and_update(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    assert connection.id == 1
    assert repository.get_connection(connection.id) == connection
    assert repository.get_connection_by_identity(connection.identity_key) == connection
    assert repository.list_connections() == [connection]

    connection.display_name = "Renamed hotspot"
    connection.updated_at_utc = FIXED_TS_LATER
    repository.update_connection(connection)
    assert repository.get_connection(connection.id).display_name == "Renamed hotspot"


def test_session_round_trip_ordering_and_pagination(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    first = repository.insert_session(
        make_session(
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-12T10:00:00Z",
            ended_at_utc="2026-12-12T11:00:00Z",
        )
    )
    second = repository.insert_session(
        make_session(
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-13T10:00:00Z",
            ended_at_utc="2026-12-13T11:00:00Z",
        )
    )
    third = repository.insert_session(
        make_session(
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T10:00:00Z",
            ended_at_utc="2026-12-14T11:00:00Z",
        )
    )

    assert repository.count_sessions() == 3
    assert repository.list_sessions(limit=2) == [third, second]
    assert repository.list_sessions(limit=2, offset=2) == [first]
    assert repository.get_session(second.id) == second


def test_open_session_lookup(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    assert repository.get_open_session() is None
    active = repository.insert_session(make_session(connection_id=connection.id))
    assert repository.get_open_session() == active


def test_session_delete_cascades_to_children(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(make_session(connection_id=connection.id))
    session_id = session.id

    repository.insert_usage_sample(
        UsageSample(
            session_id=session_id,
            sampled_at_utc=FIXED_TS_LATER,
            interval_seconds=60,
            rx_bytes_cumulative=10,
            tx_bytes_cumulative=20,
            rx_delta_bytes=10,
            tx_delta_bytes=20,
            down_mbps=1.0,
            up_mbps=2.0,
        )
    )
    repository.insert_gap(
        SessionGap(
            session_id=session_id,
            kind="recovery",
            started_at_utc="2026-12-14T16:20:00Z",
            ended_at_utc="2026-12-14T16:30:00Z",
            duration_seconds=600,
        )
    )
    repository.upsert_checkpoint(
        SessionCheckpoint(
            session_id=session_id,
            checked_at_utc=FIXED_TS_LATER,
            duration_seconds=600,
            rx_bytes=10,
            tx_bytes=20,
        )
    )
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=session_id,
            connection_id=connection.id,
            direction="down",
            started_at_utc=FIXED_TS,
            observed_mbps=5.0,
            baseline_mbps=50.0,
            cycle_usage_bytes=1_000,
            created_at_utc=FIXED_TS,
        )
    )

    assert repository.delete_session(session_id) is True
    assert repository.get_session(session_id) is None
    assert repository.list_usage_samples(session_id) == []
    assert repository.list_gaps(session_id) == []
    assert repository.get_checkpoint(session_id) is None
    assert repository.list_speed_drops(session_id=session_id) == []


def test_connection_delete_is_restricted_while_sessions_exist(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(make_session(connection_id=connection.id))
    with pytest.raises(sqlite3.IntegrityError):
        repository.delete_connection(connection.id)
    repository.delete_session(session.id)
    assert repository.delete_connection(connection.id) is True


def test_connection_delete_is_restricted_while_drop_events_exist(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(make_session(connection_id=connection.id))
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=session.id,
            connection_id=connection.id,
            direction="down",
            started_at_utc=FIXED_TS,
            observed_mbps=5.0,
            baseline_mbps=50.0,
            cycle_usage_bytes=1_000,
            created_at_utc=FIXED_TS,
        )
    )
    with pytest.raises(sqlite3.IntegrityError):
        repository.delete_connection(connection.id)


def test_speed_drop_update_round_trip(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(make_session(connection_id=connection.id))
    drop = repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=session.id,
            connection_id=connection.id,
            direction="down",
            started_at_utc=FIXED_TS,
            observed_mbps=5.0,
            baseline_mbps=50.0,
            cycle_usage_bytes=1_000,
            created_at_utc=FIXED_TS,
        )
    )
    drop.ended_at_utc = FIXED_TS_LATER
    drop.observed_mbps = 4.5
    drop.notified_at_utc = FIXED_TS
    repository.update_speed_drop(drop)
    stored = repository.get_speed_drop(drop.id)
    assert stored.ended_at_utc == FIXED_TS_LATER
    assert stored.observed_mbps == 4.5
    assert stored.notified_at_utc == FIXED_TS


def test_raw_not_null_and_check_violations(repository) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        repository.execute(
            "INSERT INTO connections (identity_key) VALUES ('only-a-key')"
        )

    connection = repository.insert_connection(make_connection(id=None))
    with pytest.raises(sqlite3.IntegrityError):
        repository.execute(
            """
            INSERT INTO sessions (
                connection_id, started_at_utc, duration_seconds, rx_bytes, tx_bytes,
                state, recovery_gap_seconds, created_at_utc, updated_at_utc
            ) VALUES (?, ?, -1, 0, 0, 'active', 0, ?, ?)
            """,
            (connection.id, FIXED_TS, FIXED_TS, FIXED_TS),
        )

    with pytest.raises(sqlite3.IntegrityError):
        repository.execute(
            """
            INSERT INTO sessions (
                connection_id, started_at_utc, duration_seconds, rx_bytes, tx_bytes,
                state, recovery_gap_seconds, created_at_utc, updated_at_utc
            ) VALUES (999, ?, 0, 0, 0, 'active', 0, ?, ?)
            """,
            (FIXED_TS, FIXED_TS, FIXED_TS),
        )


def test_settings_and_designation_persistence(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    assert repository.get_designated_connection() is None

    setting = repository.set_setting("window_width", "1280", FIXED_TS)
    assert setting.value == "1280"
    assert repository.get_setting_value("window_width") == "1280"
    assert repository.list_settings()[0].key == "window_width"
    assert repository.delete_setting("window_width") is True

    repository.set_designated_connection(connection.id)
    assert repository.get_designated_connection() == connection
    assert repository.clear_designated_connection() is True
    assert repository.get_designated_connection() is None

    with pytest.raises(ValueError):
        repository.set_designated_connection(999)

    repository.set_setting("designated_connection_id", "999", FIXED_TS)
    assert repository.get_designated_connection() is None


def test_usage_cycle_and_baseline_round_trip(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    cycle = UsageCycle(anchor_date="2026-12-01", updated_at_utc=FIXED_TS, start_day=31)
    repository.upsert_usage_cycle(cycle)
    assert repository.get_usage_cycle() == cycle

    cycle.start_day = 15
    cycle.updated_at_utc = FIXED_TS_LATER
    repository.upsert_usage_cycle(cycle)
    assert repository.get_usage_cycle().start_day == 15

    baseline = SpeedBaseline(
        connection_id=connection.id,
        direction="down",
        mbps=50.0,
        observation_seconds=600,
        sample_count=10,
        established_at_utc=FIXED_TS,
        updated_at_utc=FIXED_TS,
    )
    repository.upsert_baseline(baseline)
    assert repository.get_baseline(connection.id, "down") == baseline

    baseline.mbps = 55.0
    repository.upsert_baseline(baseline)
    assert repository.get_baseline(connection.id, "down").mbps == 55.0


def test_alert_rule_and_event_crud_and_cascade(repository) -> None:
    rule = repository.insert_alert_rule(
        AlertRule(
            threshold_bytes=1_000_000,
            period="day",
            created_at_utc=FIXED_TS,
            updated_at_utc=FIXED_TS,
        )
    )
    assert repository.get_alert_rule(rule.id) == rule
    assert repository.list_alert_rules() == [rule]

    event = repository.insert_alert_event(
        AlertEvent(
            rule_id=rule.id,
            fired_at_utc=FIXED_TS,
            period_key="day:2026-12-14",
            usage_bytes=1_000_001,
        )
    )
    assert repository.list_alert_events(rule.id) == [event]

    with pytest.raises(sqlite3.IntegrityError):
        repository.insert_alert_event(
            AlertEvent(
                rule_id=rule.id,
                fired_at_utc=FIXED_TS_LATER,
                period_key="day:2026-12-14",
                usage_bytes=2_000_000,
            )
        )

    rule.enabled = 0
    rule.last_notified_period_key = "day:2026-12-14"
    rule.updated_at_utc = FIXED_TS_LATER
    repository.update_alert_rule(rule)
    assert repository.get_alert_rule(rule.id).enabled == 0

    assert repository.delete_alert_rule(rule.id) is True
    assert repository.list_alert_events(rule.id) == []
