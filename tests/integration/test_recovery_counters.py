"""US6 integration test: counter re-baselining after recovery downtime (T084)."""

from __future__ import annotations

from fakes import FakeClock, FakeTrafficSource, make_connection

from mobile_data_monitor.services.recovery_service import RecoveryService
from mobile_data_monitor.services.repository import initialize_database
from mobile_data_monitor.services.session_service import SessionService


def test_resume_rebaselines_counters_so_downtime_traffic_is_not_attributed(
    tmp_database_path,
) -> None:
    clock = FakeClock()
    repository = initialize_database(tmp_database_path)
    connection = repository.insert_connection(make_connection(id=None))

    crash_source = FakeTrafficSource(
        clock=clock, initial_rx=0, initial_tx=0, rx_step=250_000, tx_step=125_000
    )
    crashed = SessionService(repository, crash_source, clock)
    crashed.start(connection)
    for _ in range(65):
        clock.advance(1)
        crashed.tick()
    before_crash = crashed.get_snapshot()

    # The interface kept carrying traffic while the app was down: the next read
    # starts far above the pre-crash counters.
    clock.advance(300)
    downtime_rx, downtime_tx = 50_000_000, 25_000_000
    resumed_source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={"wlan0": (downtime_rx, downtime_tx)},
        steps_by_interface={"wlan0": (250_000, 125_000)},
    )
    restarted = SessionService(repository, resumed_source, clock)
    recovery = RecoveryService(repository, clock, restarted)

    candidate = recovery.detect()
    assert candidate is not None
    checkpoint_rx = candidate.rx_bytes
    checkpoint_tx = candidate.tx_bytes
    assert checkpoint_rx <= before_crash.rx_bytes

    snapshot = recovery.resume()
    assert snapshot.rx_bytes == checkpoint_rx
    assert snapshot.tx_bytes == checkpoint_tx
    assert snapshot.counter_reset_count == 0

    # Five post-resume seconds add only five seconds of real deltas.
    for _ in range(5):
        clock.advance(1)
        restarted.tick()
    continued = restarted.get_snapshot()
    assert continued.rx_bytes == checkpoint_rx + 5 * 250_000
    assert continued.tx_bytes == checkpoint_tx + 5 * 125_000
    assert continued.rx_bytes < checkpoint_rx + downtime_rx

    # No gap of kind counter_reset or suspend was created by the downtime itself.
    kinds = [gap.kind for gap in repository.list_gaps(candidate.session_id)]
    assert "counter_reset" not in kinds
    assert "suspend" not in kinds
    assert "recovery" in kinds

    restarted.stop()
    stored = repository.get_session(candidate.session_id)
    assert stored.state == "completed"
    assert stored.rx_bytes == continued.rx_bytes
    repository.close()
