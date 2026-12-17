"""Database failure modes: corrupt, unreadable, read-only, and full disk (T148)."""

from __future__ import annotations

import os
import sqlite3

import pytest

from fakes import FakeClock, FakeNotifier, FakeTrafficSource, make_connection

from mobile_data_monitor.services.repository import (
    DatabaseOpenError,
    FreshStartConfirmationRequired,
    initialize_database,
    initialize_database_with_fallback,
    start_fresh_database,
)
from mobile_data_monitor.services.session_service import SessionService


def test_corrupt_database_reports_and_is_never_overwritten(tmp_path) -> None:
    database = tmp_path / "data" / "mobile-data-monitor.sqlite3"
    database.parent.mkdir()
    original = b"this is not a sqlite database"
    database.write_bytes(original)

    with pytest.raises(DatabaseOpenError) as error:
        initialize_database(database)
    assert error.value.storage_unavailable is False
    assert str(database) in str(error.value)
    assert database.read_bytes() == original

    # A fresh start requires explicit confirmation and keeps the old file.
    with pytest.raises(FreshStartConfirmationRequired):
        start_fresh_database(database)
    assert database.read_bytes() == original

    fresh = start_fresh_database(database, confirmed=True)
    try:
        assert fresh.count_sessions() == 0
    finally:
        fresh.close()
    backups = list(database.parent.glob("mobile-data-monitor.sqlite3.unreadable-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original


def test_unopenable_path_reports_without_clobbering_existing_file(tmp_path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("keep", encoding="utf-8")
    with pytest.raises(DatabaseOpenError):
        initialize_database(blocker / "mobile-data-monitor.sqlite3")
    assert blocker.read_text(encoding="utf-8") == "keep"


@pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores directory permissions"
)
def test_read_only_data_location_continues_in_memory_with_warning(
    tmp_path, monkeypatch
) -> None:
    directory = tmp_path / "readonly"
    directory.mkdir()
    database = directory / "mobile-data-monitor.sqlite3"
    directory.chmod(0o500)

    def read_only_chmod(*_args, **_kwargs):
        raise OSError(30, "Read-only file system")

    # A directory on a read-only mount cannot be chmod-ed back to writable.
    real_chmod = os.chmod
    monkeypatch.setattr(
        "mobile_data_monitor.services.repository.os.chmod", read_only_chmod
    )
    try:
        repository, warning = initialize_database_with_fallback(database)
    finally:
        real_chmod(directory, 0o700)

    assert warning is not None
    assert warning
    try:
        connection = repository.insert_connection(make_connection(id=None))
        assert connection.id is not None
        assert repository.count_sessions() == 0
    finally:
        repository.close()
    assert not database.exists()


def test_disk_write_failure_keeps_session_open_in_memory_and_marks_it(
    repository, monkeypatch
) -> None:
    clock = FakeClock()
    notifier = FakeNotifier()
    service = SessionService(
        repository,
        FakeTrafficSource(
            clock=clock,
            counters_by_interface={"wlan0": (0, 0)},
            steps_by_interface={"wlan0": (250_000, 125_000)},
        ),
        clock,
        notifier=notifier,
    )
    connection = repository.insert_connection(make_connection(id=None))
    service.start(connection)

    def fail_insert(_sample):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(repository, "insert_usage_sample", fail_insert)
    snapshot = None
    for _ in range(60):
        clock.advance(1)
        snapshot = service.tick()

    assert service.is_active is True
    assert snapshot is not None
    assert snapshot.last_error == "disk_write_failed"
    assert snapshot.rx_bytes > 0
    assert snapshot.tx_bytes > 0
    assert any(
        item["kind"] == "disk_write_failed" for item in notifier.notifications
    )
    stored = repository.get_session(snapshot.session_id)
    assert stored.state == "active"
