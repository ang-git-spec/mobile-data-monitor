"""Measurement accuracy against a scripted 10-minute reference transfer (T144)."""

from __future__ import annotations

import pytest

from fakes import FakeClock, FakeTrafficSource, make_connection

from mobile_data_monitor.domain.units import byte_delta_to_mbps
from mobile_data_monitor.services.session_service import SessionService

RX_PER_SECOND = 250_000
TX_PER_SECOND = 125_000
REFERENCE_SECONDS = 600


def test_ten_minute_reference_transfer_stays_within_two_percent(repository) -> None:
    clock = FakeClock()
    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={"wlan0": (0, 0)},
        steps_by_interface={"wlan0": (RX_PER_SECOND, TX_PER_SECOND)},
    )
    connection = repository.insert_connection(make_connection(id=None))
    service = SessionService(repository, source, clock)
    service.start(connection)

    snapshot = None
    for _ in range(REFERENCE_SECONDS):
        clock.advance(1)
        snapshot = service.tick()

    reference_rx = REFERENCE_SECONDS * RX_PER_SECOND
    reference_tx = REFERENCE_SECONDS * TX_PER_SECOND
    assert snapshot.rx_bytes == reference_rx
    assert snapshot.tx_bytes == reference_tx
    assert snapshot.total_bytes == reference_rx + reference_tx
    assert snapshot.duration_seconds == REFERENCE_SECONDS

    reference_down_mbps = byte_delta_to_mbps(RX_PER_SECOND, 1.0)
    reference_up_mbps = byte_delta_to_mbps(TX_PER_SECOND, 1.0)
    assert snapshot.down_mbps == pytest.approx(reference_down_mbps, rel=0.02)
    assert snapshot.up_mbps == pytest.approx(reference_up_mbps, rel=0.02)
    assert snapshot.eval_down_mbps == pytest.approx(reference_down_mbps, rel=0.02)
    assert snapshot.eval_up_mbps == pytest.approx(reference_up_mbps, rel=0.02)

    service.stop()
    stored = repository.get_session(snapshot.session_id)
    assert stored.rx_bytes == reference_rx
    assert stored.tx_bytes == reference_tx
    assert stored.duration_seconds == REFERENCE_SECONDS
