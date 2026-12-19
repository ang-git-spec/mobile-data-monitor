"""US7 contract tests: local notification sender and stable notification IDs."""

from __future__ import annotations

from fakes import FakeNotifier

from mobile_data_monitor.domain.models import AlertRule, SpeedDropEvent
from mobile_data_monitor.services.notification_service import NotificationService


class FakeApplication:
    """Record Gio notifications exactly as ``Gtk.Application`` would receive them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.fail = False

    def send_notification(self, notification_id: str, notification) -> None:
        if self.fail:
            raise RuntimeError("notification daemon unavailable")
        self.calls.append((notification_id, notification))

    def ids(self) -> list[str]:
        return [notification_id for notification_id, _ in self.calls]


def _rule(rule_id: int = 7, period: str = "day") -> AlertRule:
    return AlertRule(
        id=rule_id,
        threshold_bytes=5_000_000_000,
        period=period,
        enabled=1,
        created_at_utc="2026-12-14T16:00:00Z",
        updated_at_utc="2026-12-14T16:00:00Z",
    )


def _drop(event_id: int = 3, direction: str = "down") -> SpeedDropEvent:
    return SpeedDropEvent(
        id=event_id,
        session_id=1,
        connection_id=1,
        direction=direction,
        started_at_utc="2026-12-14T16:00:00Z",
        observed_mbps=0.8,
        baseline_mbps=12.4,
        cycle_usage_bytes=1_000_000,
        created_at_utc="2026-12-14T16:00:00Z",
    )


def test_usage_alert_id_title_body_and_once_per_period() -> None:
    application = FakeApplication()
    service = NotificationService(application=application)

    notification_id = service.usage_alert(_rule(), "day:2026-12-14", 5_500_000_000)
    assert notification_id == "alert-rule-7-day:2026-12-14"
    assert application.ids() == [notification_id]
    record = service.sent[0]
    assert record["id"] == notification_id
    assert record["title"] == "Data usage alert"
    assert record["body"] == "You reached 5.0 GB for today."
    assert record["delivered"] is True

    # The same ID is never delivered twice in one period.
    assert service.usage_alert(_rule(), "day:2026-12-14", 6_000_000_000) == notification_id
    assert application.ids() == [notification_id]
    assert service.sent_ids == (notification_id,)

    # Month wording differs and uses its own key.
    service.usage_alert(_rule(8, "month"), "month:2026-12", 5_000_000_000)
    assert service.sent[-1]["body"] == "You reached 5.0 GB for this month."


def test_suspected_drop_wording_never_confirms_carrier_action() -> None:
    application = FakeApplication()
    service = NotificationService(application=application)
    notification_id = service.suspected_drop(_drop())
    assert notification_id == "drop-3"
    assert application.ids() == ["drop-3"]
    record = service.sent[0]
    assert record["title"] == "Suspected speed drop"
    body = record["body"]
    assert body == "Suspected drop: download speed 0.80 Mbps (baseline 12.40 Mbps)."
    assert "confirmed" not in body.lower()

    service.suspected_drop(_drop(event_id=4, direction="up"))
    assert "upload speed" in service.sent[-1]["body"]


def test_recovery_prompt_is_high_priority_and_once_per_session() -> None:
    from gi.repository import Gio

    application = FakeApplication()
    service = NotificationService(application=application)
    assert service.recovery_prompt(42) == "recovery-42"
    assert service.recovery_prompt(42) == "recovery-42"
    assert application.ids() == ["recovery-42"]
    record = service.sent[0]
    assert record["title"] == "Unfinished session found"
    assert record["body"] == (
        "A previous session was interrupted. Resume or finalize it."
    )
    assert record["priority"] == Gio.NotificationPriority.HIGH


def test_connection_lost_is_once_per_outage_not_once_per_retry() -> None:
    application = FakeApplication()
    service = NotificationService(application=application)
    assert service.connection_lost(9) == "connection-lost-9"
    assert service.connection_lost(9) == "connection-lost-9"
    assert application.ids() == ["connection-lost-9"]
    record = service.sent[0]
    assert record["title"] == "Hotspot disconnected"
    assert record["body"] == (
        "Counting is paused. Reconnect the designated hotspot."
    )

    # After reconnection, a later outage in the same session notifies again.
    service.connection_restored(9)
    service.connection_lost(9)
    assert application.ids() == ["connection-lost-9", "connection-lost-9"]


def test_fallback_is_used_when_daemon_is_unavailable() -> None:
    application = FakeApplication()
    application.fail = True
    fallback = FakeNotifier()
    service = NotificationService(application=application, fallback=fallback)

    delivered = service.send("drop-5", "Suspected speed drop", "Suspected drop.")
    assert delivered is False
    assert service.last_error == "notification daemon unavailable"
    assert fallback.notifications == [
        {"title": "Suspected speed drop", "body": "Suspected drop.", "kind": "info"}
    ]
    recorded = service.sent[0]
    assert recorded["fallback"] is True
    assert recorded["delivered"] is False


def test_fallback_is_used_without_an_application() -> None:
    fallback = FakeNotifier()
    service = NotificationService(fallback=fallback)
    assert service.recovery_prompt(1) == "recovery-1"
    assert fallback.notifications[0]["title"] == "Unfinished session found"
    assert service.sent[0]["delivered"] is False


def test_notify_adapter_maps_session_kinds_to_stable_ids() -> None:
    application = FakeApplication()
    service = NotificationService(application=application)

    service.notify(
        "Hotspot unavailable", "Counting is paused.", kind="connection_lost", session_id=5
    )
    service.notify(
        "Hotspot unavailable", "Counting is paused.", kind="connection_lost", session_id=5
    )
    assert application.ids() == ["connection-lost-5"]

    service.notify(
        "Hotspot reconnected", "Counting resumed.", kind="connection_restored", session_id=5
    )
    service.notify(
        "Hotspot unavailable", "Counting is paused.", kind="connection_lost", session_id=5
    )
    assert application.ids() == ["connection-lost-5", "connection-lost-5"]

    service.notify(
        "Monitored connection changed",
        "Now counting only X.",
        kind="connection_changed",
    )
    assert application.ids()[-1] == "connection_changed-2"


def test_usage_alert_body_names_the_selected_metric() -> None:
    application = FakeApplication()
    service = NotificationService(application=application)

    download = _rule(period="day")
    download.metric = "download"
    service.usage_alert(download, "day:2026-12-14", 5_500_000_000)
    assert service.sent[-1]["body"] == "You reached 5.0 GB downloaded for today."

    upload = _rule(rule_id=8, period="week")
    upload.metric = "upload"
    service.usage_alert(upload, "week:2026-W51", 5_500_000_000)
    assert service.sent[-1]["body"] == "You reached 5.0 GB uploaded for this week."
