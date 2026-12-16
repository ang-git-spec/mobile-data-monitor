"""US7 integration tests: rule CRUD, once-per-period firing, and startup catch-up."""

from __future__ import annotations

import pytest

from fakes import FakeClock, make_connection, make_session

from mobile_data_monitor.domain.models import UsageSample
from mobile_data_monitor.services.alert_service import AlertService


class RecordingNotifier:
    """Record usage-alert calls instead of touching the desktop."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, str, int]] = []

    def usage_alert(self, rule, period_key: str, usage_bytes: int) -> str:
        self.calls.append((int(rule.id), period_key, int(usage_bytes)))
        return f"alert-rule-{rule.id}-{period_key}"


def _service(repository, clock: FakeClock, notifier=None) -> AlertService:
    return AlertService(repository, notifier=notifier, clock=clock)


def test_rule_crud_and_persistence(repository) -> None:
    clock = FakeClock()
    service = _service(repository, clock)
    rule = service.create_rule(5_000_000_000, "day")
    assert rule.id is not None
    assert service.list_rules()[0].threshold_bytes == 5_000_000_000

    updated = service.update_rule(
        rule, threshold_bytes=50_000_000_000, period="month", enabled=False
    )
    assert updated.threshold_bytes == 50_000_000_000
    assert updated.period == "month"
    assert updated.enabled == 0

    # A second service over the same database sees the persisted rule.
    reopened = _service(repository, clock)
    stored = reopened.list_rules()[0]
    assert (stored.threshold_bytes, stored.period, stored.enabled) == (
        50_000_000_000,
        "month",
        0,
    )

    assert service.delete_rule(rule.id) is True
    assert service.list_rules() == []
    assert service.delete_rule(rule.id) is False


def test_once_per_period_then_fires_again_next_period(repository) -> None:
    clock = FakeClock()
    notifier = RecordingNotifier()
    service = _service(repository, clock, notifier)
    rule = service.create_rule(1_000_000_000, "day")

    service.add_usage(1_500_000_000)
    fired = service.evaluate()
    assert len(fired) == 1
    assert fired[0].rule_id == rule.id
    assert fired[0].period_key == "day:2026-12-14"
    assert notifier.calls == [(rule.id, "day:2026-12-14", 1_500_000_000)]
    assert service.list_rules()[0].last_notified_period_key == "day:2026-12-14"

    # More usage in the same period does not notify again.
    clock.advance(10)
    service.add_usage(500_000_000)
    assert service.evaluate() == []
    assert len(notifier.calls) == 1
    assert len(service.list_events()) == 1

    # The next local day is a new period key.
    clock.advance(86_400)
    service.add_usage(1_200_000_000)
    fired = service.evaluate()
    assert len(fired) == 1
    assert fired[0].period_key == "day:2026-12-15"
    assert len(notifier.calls) == 2
    assert len(service.list_events()) == 2


def test_disabled_rule_and_no_rules_never_notify(repository) -> None:
    clock = FakeClock()
    notifier = RecordingNotifier()
    service = _service(repository, clock, notifier)
    assert service.evaluate() == []
    assert notifier.calls == []

    service.create_rule(1_000_000_000, "day", enabled=False)
    service.add_usage(5_000_000_000)
    assert service.evaluate() == []
    assert notifier.calls == []
    assert service.list_events() == []


def test_evaluation_is_rate_limited_to_five_seconds_unless_forced(repository) -> None:
    clock = FakeClock()
    service = _service(repository, clock)
    service.create_rule(1_000_000_000, "day")
    service.add_usage(2_000_000_000)
    assert len(service.evaluate()) == 1

    # A second rule crossing immediately is held back by the rate limit.
    service.create_rule(1_000_000_000, "week")
    assert service.evaluate() == []
    clock.advance(5)
    assert len(service.evaluate()) == 1


def test_app_closed_exceeded_rules_show_in_app_without_notification(
    repository,
) -> None:
    clock = FakeClock()
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T10:00:00Z",
            ended_at_utc="2026-12-14T10:10:00Z",
            created_at_utc="2026-12-14T10:00:00Z",
            updated_at_utc="2026-12-14T10:10:00Z",
            rx_bytes=6_000_000_000,
            tx_bytes=0,
            duration_seconds=600,
        )
    )
    repository.insert_usage_sample(
        UsageSample(
            session_id=session.id,
            sampled_at_utc="2026-12-14T10:10:00Z",
            interval_seconds=600,
            rx_bytes_cumulative=6_000_000_000,
            tx_bytes_cumulative=0,
            rx_delta_bytes=6_000_000_000,
            tx_delta_bytes=0,
            down_mbps=8.0,
            up_mbps=0.0,
        )
    )
    notifier = RecordingNotifier()
    service = _service(repository, clock, notifier)
    rule = service.create_rule(5_000_000_000, "day")

    exceeded = service.check_exceeded_on_startup()
    assert [item.id for item in exceeded] == [rule.id]
    assert service.exceeded_evaluations[0].usage_bytes == 6_000_000_000
    # No late notification and no event row: the app only indicates it.
    assert notifier.calls == []
    assert service.list_events() == []
    assert service.list_rules()[0].last_notified_period_key is None

    service.clear_exceeded()
    assert service.exceeded_evaluations == ()


def test_session_period_uses_the_open_session_total(repository) -> None:
    clock = FakeClock()
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="interrupted",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc=None,
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:00:00Z",
            rx_bytes=2_000_000_000,
            tx_bytes=500_000_000,
        )
    )
    notifier = RecordingNotifier()
    service = _service(repository, clock, notifier)
    service.create_rule(1_000_000_000, "session")

    fired = service.evaluate()
    assert len(fired) == 1
    assert fired[0].period_key == f"session:{session.id}"
    assert notifier.calls[0][2] == 2_500_000_000


def test_unknown_period_is_rejected(repository) -> None:
    service = _service(repository, FakeClock())
    with pytest.raises(ValueError):
        service.create_rule(1_000, "year")
    with pytest.raises(ValueError):
        service.usage_bytes("year")
