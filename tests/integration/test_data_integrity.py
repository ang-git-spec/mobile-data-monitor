"""Cross-field data integrity after a real measured session with a drop (T150)."""

from __future__ import annotations

from fakes import FakeClock, FakeTrafficSource, make_connection

from mobile_data_monitor.domain.units import parse_utc
from mobile_data_monitor.services.session_service import SessionService

HIGH_RX = 1_250_000
HIGH_TX = 625_000
LOW_RX = 250_000
LOW_TX = 125_000


def _scripted(clock: FakeClock, phases) -> FakeTrafficSource:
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


def test_generated_session_data_satisfies_cross_field_rules(repository) -> None:
    clock = FakeClock()
    connection = repository.insert_connection(make_connection(id=None))
    service = SessionService(
        repository,
        _scripted(clock, [(600, HIGH_RX, HIGH_TX), (120, LOW_RX, LOW_TX)]),
        clock,
    )
    started = service.start(connection)
    for _ in range(720):
        clock.advance(1)
        service.tick()
    service.stop()

    session = repository.get_session(started.session_id)
    samples = repository.list_usage_samples(started.session_id)
    gaps = repository.list_gaps(started.session_id)
    drops = repository.list_speed_drops(session_id=started.session_id)

    assert session.state == "completed"
    assert samples
    assert drops, "the low-speed phase should have produced a suspected drop"

    # Sample cumulative counters are monotonic and their deltas never exceed totals.
    previous_rx = previous_tx = 0
    for sample in samples:
        assert sample.rx_bytes_cumulative >= previous_rx
        assert sample.tx_bytes_cumulative >= previous_tx
        previous_rx = sample.rx_bytes_cumulative
        previous_tx = sample.tx_bytes_cumulative
    assert sum(sample.rx_delta_bytes for sample in samples) <= session.rx_bytes
    assert sum(sample.tx_delta_bytes for sample in samples) <= session.tx_bytes
    assert samples[-1].rx_bytes_cumulative == session.rx_bytes

    # Every gap duration matches its timestamps within one second.
    for gap in gaps:
        measured = (
            parse_utc(gap.ended_at_utc) - parse_utc(gap.started_at_utc)
        ).total_seconds()
        assert abs(measured - gap.duration_seconds) <= 1

    # A drop event always references an established baseline for its direction.
    for event in drops:
        baseline = repository.get_baseline(event.connection_id, event.direction)
        assert baseline is not None
        assert baseline.mbps > 0
        assert event.baseline_mbps > 0
        assert event.status == "suspected"
        assert event.observed_mbps <= event.baseline_mbps
