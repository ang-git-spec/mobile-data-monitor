"""Repository filtering by connection and UTC window (History filters)."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import UsageSample
from mobile_data_monitor.domain.periods import DateTimeRange, Period

TZ = ZoneInfo("America/New_York")
GB = 1_000_000_000


def _connection(repository, name: str, uuid: str):
    return repository.insert_connection(
        make_connection(
            id=None,
            identity_key=f"uuid:{uuid}|ssid:{name}",
            nm_uuid=uuid,
            ssid=name,
            display_name=name,
        )
    )


def _session(repository, connection_id: int, started: str, ended: str):
    return repository.insert_session(
        make_session(
            id=None,
            connection_id=connection_id,
            state="completed",
            started_at_utc=started,
            ended_at_utc=ended,
            created_at_utc=started,
            updated_at_utc=ended,
        )
    )


def _sample(repository, session_id: int, sampled_at: str, rx: int, tx: int) -> None:
    repository.insert_usage_sample(
        UsageSample(
            session_id=session_id,
            sampled_at_utc=sampled_at,
            interval_seconds=60,
            rx_bytes_cumulative=rx,
            tx_bytes_cumulative=tx,
            rx_delta_bytes=rx,
            tx_delta_bytes=tx,
            down_mbps=10.0,
            up_mbps=1.0,
        )
    )


def _seed(repository):
    eucalipto = _connection(
        repository, "eucalipto", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    )
    merkabah = _connection(
        repository, "MERKABAH 1", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    )
    euc_session = _session(
        repository, eucalipto.id, "2026-12-14T16:00:00Z", "2026-12-14T16:30:00Z"
    )
    _sample(repository, euc_session.id, "2026-12-14T16:10:00Z", 1_500_000_000, 500_000_000)
    _sample(repository, euc_session.id, "2026-12-14T16:20:00Z", 500_000_000, 100_000_000)
    merk_session = _session(
        repository, merkabah.id, "2026-12-14T18:00:00Z", "2026-12-14T18:30:00Z"
    )
    _sample(repository, merk_session.id, "2026-12-14T18:10:00Z", 2_000_000_000, 1_000_000_000)
    return eucalipto, merkabah, euc_session, merk_session


def test_statistics_between_aggregates_by_connection_and_window(repository) -> None:
    eucalipto, merkabah, _euc, _merk = _seed(repository)

    window = ("2026-12-14T15:00:00Z", "2026-12-14T17:00:00Z")
    euc = repository.statistics_between(*window, connection_id=eucalipto.id)
    assert euc.session_count == 1
    assert euc.rx_bytes == 2 * GB
    assert euc.tx_bytes == 600_000_000
    assert euc.total_bytes == 2_600_000_000
    assert {row.connection_name for row in euc.rows} == {"eucalipto"}

    merk = repository.statistics_between(*window, connection_id=merkabah.id)
    assert merk.session_count == 0
    assert merk.rx_bytes == 0

    full_day = ("2026-12-14T05:00:00Z", "2026-12-15T05:00:00Z")
    both = repository.statistics_between(*full_day)
    assert both.session_count == 2
    assert both.rx_bytes == 4 * GB
    assert both.tx_bytes == 1_600_000_000
    assert both.duration_seconds == 3_600

    merk_all = repository.statistics_between(*full_day, connection_id=merkabah.id)
    assert merk_all.session_count == 1
    assert merk_all.rx_bytes == 2 * GB
    assert merk_all.tx_bytes == 1 * GB
    assert merk_all.rows[0].connection_name == "MERKABAH 1"


def test_period_statistics_accepts_a_connection_filter(repository) -> None:
    eucalipto, _merkabah, _euc, _merk = _seed(repository)
    period = Period("day", date(2026, 12, 14), TZ)
    unfiltered = repository.period_statistics(period)
    filtered = repository.period_statistics(period, connection_id=eucalipto.id)
    assert unfiltered.session_count == 2
    assert unfiltered.rx_bytes == 4 * GB
    assert filtered.session_count == 1
    assert filtered.rx_bytes == 2 * GB
    assert filtered.tx_bytes == 600_000_000


def test_summary_count_and_pages_honor_connection_and_overlap(repository) -> None:
    eucalipto, merkabah, euc_session, merk_session = _seed(repository)

    assert repository.count_sessions_filtered() == 2
    assert repository.count_sessions_filtered(connection_id=eucalipto.id) == 1
    assert repository.count_sessions_filtered(connection_id=merkabah.id) == 1

    # Overlap semantics: a window inside a session still lists it.
    inside = ("2026-12-14T16:05:00Z", "2026-12-14T16:15:00Z")
    page = repository.list_session_summaries_filtered(
        limit=10, start_at_utc=inside[0], end_at_utc=inside[1]
    )
    assert [summary.id for summary in page] == [euc_session.id]
    assert repository.count_sessions_filtered(
        start_at_utc=inside[0], end_at_utc=inside[1]
    ) == 1

    after = ("2026-12-14T17:00:00Z", "2026-12-14T17:30:00Z")
    assert repository.list_session_summaries_filtered(
        limit=10, start_at_utc=after[0], end_at_utc=after[1]
    ) == []
    assert repository.count_sessions_filtered(
        start_at_utc=after[0], end_at_utc=after[1]
    ) == 0

    merk_page = repository.list_session_summaries_filtered(
        limit=10,
        connection_id=merkabah.id,
        start_at_utc="2026-12-14T17:00:00Z",
        end_at_utc="2026-12-14T19:00:00Z",
    )
    assert [summary.id for summary in merk_page] == [merk_session.id]


def test_local_datetime_range_boundaries_select_the_expected_samples(
    repository,
) -> None:
    eucalipto, _merkabah, _euc, _merk = _seed(repository)
    # 10:30-12:00 local (EST, UTC-5) covers 15:30Z-17:00:01Z: eucalipto only.
    selected = DateTimeRange(
        start=datetime(2026, 12, 14, 10, 30),
        end=datetime(2026, 12, 14, 12, 0),
        tz=TZ,
    )
    stats = repository.statistics_between(
        selected.start_utc_iso,
        selected.end_utc_iso,
        connection_id=eucalipto.id,
    )
    assert stats.rx_bytes == 2 * GB
    assert stats.session_count == 1

    # 12:30-14:00 local covers MERKABAH 1 only.
    afternoon = DateTimeRange(
        start=datetime(2026, 12, 14, 12, 30),
        end=datetime(2026, 12, 14, 14, 0),
        tz=TZ,
    )
    stats = repository.statistics_between(
        afternoon.start_utc_iso, afternoon.end_utc_iso
    )
    assert stats.rx_bytes == 2 * GB
    assert stats.rows[0].connection_name == "MERKABAH 1"
