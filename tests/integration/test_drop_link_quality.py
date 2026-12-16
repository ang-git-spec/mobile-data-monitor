"""US8 integration tests: link-quality context present and unavailable."""

from __future__ import annotations

from fakes import (
    FakeClock,
    FakeNetworkManager,
    FakeTrafficSource,
    make_connection,
)

from mobile_data_monitor.services.session_service import SessionService

HIGH_RX = 1_250_000
HIGH_TX = 625_000
LOW_RX = 250_000
LOW_TX = 125_000


def _source(clock: FakeClock, phases) -> FakeTrafficSource:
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


def _run(repository, phases, network_manager=None):
    clock = FakeClock()
    connection = repository.insert_connection(make_connection(id=None))
    if network_manager is not None:
        network_manager.connections = [connection]
        network_manager.availability[connection.id] = True
    service = SessionService(
        repository,
        _source(clock, phases),
        clock,
        network_manager=network_manager,
    )
    service.start(connection)
    for _ in range(sum(seconds for seconds, _rx, _tx in phases)):
        clock.advance(1)
        service.tick()
    return service, connection


PHASES = [
    (600, HIGH_RX, HIGH_TX),
    (120, LOW_RX, LOW_TX),
]


def test_link_quality_is_attached_when_available(repository) -> None:
    connection = make_connection(id=1)
    manager = FakeNetworkManager([connection])
    manager.link_quality[1] = 73
    _service, stored = _run(repository, PHASES, manager)

    events = repository.list_speed_drops()
    assert len(events) == 1
    assert events[0].link_quality == 73
    samples = repository.list_usage_samples(events[0].session_id)
    assert samples[-1].link_quality == 73


def test_link_quality_is_unavailable_without_platform_support(repository) -> None:
    service = None
    connection = make_connection(id=1)
    manager = FakeNetworkManager([connection])  # no link_quality entry
    service, stored = _run(repository, PHASES, manager)

    events = repository.list_speed_drops()
    assert len(events) == 1
    assert events[0].link_quality is None
    assert service.get_snapshot().link_quality is None
    samples = repository.list_usage_samples(events[0].session_id)
    assert samples[-1].link_quality is None


def test_link_quality_is_recorded_without_any_network_manager(repository) -> None:
    service, _connection = _run(repository, PHASES, None)
    events = repository.list_speed_drops()
    assert len(events) == 1
    assert events[0].link_quality is None
    assert service.get_snapshot().link_quality is None
