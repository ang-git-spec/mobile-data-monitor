"""Alert defaults and connection-designation safety (T156)."""

from __future__ import annotations

from fakes import FakeClock, FakeTrafficSource, make_connection

from mobile_data_monitor.services.alert_service import AlertService
from mobile_data_monitor.services.session_service import SessionService


class RecordingNotifier:
    """Record any usage alert instead of touching the desktop."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, str]] = []

    def usage_alert(self, rule, period_key: str, _usage_bytes: int) -> None:
        self.calls.append((rule.id, period_key))


def test_no_alert_rules_exist_by_default_and_no_notification_is_sent(
    repository,
) -> None:
    clock = FakeClock()
    notifier = RecordingNotifier()
    service = AlertService(repository, notifier=notifier, clock=clock)
    assert repository.list_alert_rules() == []
    service.add_usage(10_000_000_000)
    assert service.evaluate() == []
    assert notifier.calls == []


def test_changing_designation_never_silently_changes_the_counted_connection(
    repository,
) -> None:
    clock = FakeClock()
    first = repository.insert_connection(make_connection(id=None))
    second = repository.insert_connection(
        make_connection(
            id=None,
            identity_key="uuid:22222222-2222-2222-2222-222222222222|ssid:Other",
            nm_uuid="22222222-2222-2222-2222-222222222222",
            ssid="Other",
            display_name="Other network",
        )
    )
    repository.set_designated_connection(first.id)
    service = SessionService(
        repository,
        FakeTrafficSource(
            clock=clock, counters_by_interface={"wlan0": (0, 0)}
        ),
        clock,
    )
    started = service.start(first)
    assert service.active_session.connection_id == first.id

    # Clearing or changing the saved designation does not touch the live session.
    repository.clear_designated_connection()
    repository.set_designated_connection(second.id)
    assert service.active_session.connection_id == first.id
    assert service.get_snapshot().connection_id == first.id

    # A mid-session change is paused and requires explicit confirmation.
    requested = service.request_connection_change(second)
    assert requested.state == "paused"
    assert service.pending_connection_change.id == second.id
    confirmed = service.confirm_connection_change(second)
    assert confirmed.state == "monitoring"
    assert service.active_session.connection_id == second.id
    stored = repository.get_session(started.session_id)
    assert stored.connection_id == second.id
