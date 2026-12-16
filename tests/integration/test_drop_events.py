"""US8 integration tests: one suspected event per degradation, recovery, notification."""

from __future__ import annotations

from fakes import FakeClock, FakeNotifier, FakeTrafficSource, make_connection

from mobile_data_monitor.services.session_service import SessionService

HIGH_RX = 1_250_000  # 10 Mbps at one read per second
HIGH_TX = 625_000
LOW_RX = 250_000  # 2 Mbps
LOW_TX = 125_000


def _scripted_source(clock: FakeClock, phases: list[tuple[int, int, int]]) -> FakeTrafficSource:
    """Build cumulative counter pairs: (seconds, rx_per_second, tx_per_second)."""
    rx = tx = 0
    pairs: list[tuple[int, int]] = [(0, 0)]
    for seconds, rx_step, tx_step in phases:
        for _ in range(seconds):
            rx += rx_step
            tx += tx_step
            pairs.append((rx, tx))
    source = FakeTrafficSource(clock=clock)
    source.queue_counters(pairs)
    return source


def _advance(service: SessionService, clock: FakeClock, seconds: int) -> None:
    for _ in range(seconds):
        clock.advance(1)
        service.tick()


def _start(phases, notifier=None, network_manager=None):
    clock = FakeClock()
    source = _scripted_source(clock, phases)
    connection = make_connection(id=1)
    service_notifier = notifier
    return clock, source, connection, service_notifier, network_manager


def test_one_suspected_event_per_degradation_recovery_then_new_event(repository) -> None:
    clock = FakeClock()
    source = _scripted_source(
        clock,
        [
            (600, HIGH_RX, HIGH_TX),  # baseline warm-up
            (240, LOW_RX, LOW_TX),  # sustained drop
            (60, HIGH_RX, HIGH_TX),  # recovery
            (180, LOW_RX, LOW_TX),  # second sustained drop
        ],
    )
    notifier = FakeNotifier()
    connection = repository.insert_connection(make_connection(id=None))
    service = SessionService(repository, source, clock, notifier=notifier)
    service.start(connection)
    _advance(service, clock, 600)

    baseline = repository.get_baseline(connection.id, "down")
    assert baseline is not None
    assert baseline.mbps == 10.0
    assert baseline.observation_seconds >= 600
    assert baseline.sample_count >= 10
    assert repository.list_speed_drops() == []

    _advance(service, clock, 120)
    events = repository.list_speed_drops(session_id=service.active_session.id)
    assert len(events) == 1
    event = events[0]
    assert event.status == "suspected"
    assert event.direction == "down"
    assert event.observed_mbps == 2.0
    assert event.baseline_mbps == 10.0
    assert event.cycle_usage_bytes > 0
    assert event.ended_at_utc is None
    assert event.notified_at_utc is not None
    assert len(notifier.notifications) == 1
    assert "Suspected" in notifier.notifications[0]["title"]
    assert "Suspected drop" in notifier.notifications[0]["body"]
    assert "confirmed" not in str(notifier.notifications[0]["body"]).lower()

    # Continuing the same degradation records no second event.
    _advance(service, clock, 120)
    assert len(repository.list_speed_drops(session_id=service.active_session.id)) == 1

    # Recovery closes the event.
    _advance(service, clock, 60)
    closed = repository.get_speed_drop(event.id)
    assert closed.ended_at_utc is not None

    # A later sustained drop creates a new event and a second notification.
    _advance(service, clock, 120)
    events = repository.list_speed_drops(session_id=service.active_session.id)
    assert len(events) == 2
    assert len(notifier.notifications) == 2


def test_brief_dip_and_idle_windows_produce_no_events(repository) -> None:
    clock = FakeClock()
    source = _scripted_source(
        clock,
        [
            (600, HIGH_RX, HIGH_TX),
            (60, LOW_RX, LOW_TX),  # brief one-minute dip
            (120, HIGH_RX, HIGH_TX),
            (60, 0, 0),  # idle minute
            (60, LOW_RX, LOW_TX),
        ],
    )
    connection = repository.insert_connection(make_connection(id=None))
    service = SessionService(repository, source, clock)
    service.start(connection)
    _advance(service, clock, 900)
    assert repository.list_speed_drops() == []


def test_baseline_is_displayed_in_the_snapshot(repository) -> None:
    clock = FakeClock()
    source = _scripted_source(clock, [(600, HIGH_RX, HIGH_TX)])
    connection = repository.insert_connection(make_connection(id=None))
    service = SessionService(repository, source, clock)
    service.start(connection)

    early = service.get_snapshot()
    _advance(service, clock, 300)
    assert service.get_snapshot().baseline_down_mbps is None
    _advance(service, clock, 300)
    snapshot = service.get_snapshot()
    assert snapshot.baseline_down_mbps == 10.0
    assert snapshot.baseline_up_mbps == 5.0
    assert snapshot.baseline_observation_seconds >= 600
    assert snapshot.baseline_sample_count >= 10
    assert snapshot.suspected_drop is False
    assert snapshot.drop_threshold_percent == 50
    assert snapshot.drop_duration_seconds == 120
    assert early.baseline_down_mbps is None
