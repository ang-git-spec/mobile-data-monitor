"""24-hour stable-traffic run: no suspected drops, no notifications (T157)."""

from __future__ import annotations

import pytest

from fakes import FakeClock, FakeNotifier, FakeTrafficSource, make_connection

from mobile_data_monitor.services.session_service import SessionService

HIGH_RX = 1_250_000
HIGH_TX = 625_000
LOW_RX = 250_000
LOW_TX = 125_000
HOURS = 24


def _scripted_pairs() -> list[tuple[int, int]]:
    rx = tx = 0
    pairs: list[tuple[int, int]] = [(0, 0)]

    def add(seconds: int, rx_step: int, tx_step: int) -> None:
        nonlocal rx, tx
        for _ in range(seconds):
            rx += rx_step
            tx += tx_step
            pairs.append((rx, tx))

    for _hour in range(HOURS):
        add(3_000, HIGH_RX, HIGH_TX)  # 50 minutes stable
        add(60, LOW_RX, LOW_TX)  # brief one-minute dip
        add(300, 0, 0)  # five idle minutes
        for _ in range(4):  # sparse minutes: 10 active seconds, 50 idle
            add(10, LOW_RX, LOW_TX)
            add(50, 0, 0)
    return pairs


@pytest.mark.slow
def test_twenty_four_hours_of_mixed_traffic_produce_no_false_positive(
    repository,
) -> None:
    clock = FakeClock()
    source = FakeTrafficSource(clock=clock)
    source.queue_counters(_scripted_pairs())
    notifier = FakeNotifier()
    connection = repository.insert_connection(make_connection(id=None))
    service = SessionService(repository, source, clock, notifier=notifier)
    service.start(connection)
    for _ in range(HOURS * 3_600):
        clock.advance(1)
        service.tick()

    snapshot = service.get_snapshot()
    assert snapshot.state == "monitoring"
    assert snapshot.duration_seconds == HOURS * 3_600
    assert snapshot.rx_bytes > 0
    assert snapshot.suspected_drop is False
    assert snapshot.baseline_down_mbps is not None
    assert repository.list_speed_drops() == []
    assert notifier.notifications == []
    assert repository.list_gaps(service.active_session.id) == []

    service.stop()
    stored = repository.get_session(snapshot.session_id)
    assert stored.state == "completed"
