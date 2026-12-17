"""Recovery and outage notification deduplication (T147)."""

from __future__ import annotations

from fakes import FakeNotifier, make_connection, make_session

from mobile_data_monitor.services.notification_service import NotificationService


class RecordingApplication:
    """Minimal stand-in for Gtk.Application's notification delivery."""

    def __init__(self, fail: bool = False) -> None:
        self.ids: list[str] = []
        self.fail = fail

    def send_notification(self, notification_id: str, _notification) -> None:
        if self.fail:
            raise RuntimeError("notification daemon unavailable")
        self.ids.append(notification_id)


def test_one_recovery_prompt_per_unfinished_session(repository) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="interrupted",
            ended_at_utc=None,
        )
    )
    application = RecordingApplication()
    service = NotificationService(application=application)

    assert service.recovery_prompt(session.id) == f"recovery-{session.id}"
    assert service.recovery_prompt(session.id) == f"recovery-{session.id}"
    assert application.ids == [f"recovery-{session.id}"]

    # Only one open session may exist at a time; after it is recovered, a new
    # unfinished session gets its own prompt.
    stored = repository.get_session(session.id)
    stored.state = "recovered"
    stored.ended_at_utc = "2026-12-14T17:00:00Z"
    repository.update_session(stored)
    other = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="interrupted",
            ended_at_utc=None,
        )
    )
    service.recovery_prompt(other.id)
    assert application.ids == [f"recovery-{session.id}", f"recovery-{other.id}"]


def test_one_connection_lost_notification_per_outage(repository) -> None:
    application = RecordingApplication()
    service = NotificationService(application=application)
    session_id = 12

    for _ in range(4):
        service.connection_lost(session_id)
    assert application.ids == [f"connection-lost-{session_id}"]

    service.connection_restored(session_id)
    service.connection_lost(session_id)
    assert application.ids == [
        f"connection-lost-{session_id}",
        f"connection-lost-{session_id}",
    ]


def test_in_app_fallback_when_desktop_notifications_are_unavailable() -> None:
    fallback = FakeNotifier()
    application = RecordingApplication(fail=True)
    service = NotificationService(application=application, fallback=fallback)

    service.recovery_prompt(3)
    service.connection_lost(3)
    service.recovery_prompt(3)
    service.connection_lost(3)

    titles = [item["title"] for item in fallback.notifications]
    assert titles == ["Unfinished session found", "Hotspot disconnected"]
    assert all(item["fallback"] is True for item in service.sent)
    assert application.ids == []
