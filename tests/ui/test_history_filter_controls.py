"""History connection and date/time filters drive totals, counts, and units."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import UsageSample

pytestmark = pytest.mark.xvfb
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
    euc = _session(
        repository, eucalipto.id, "2026-12-14T16:00:00Z", "2026-12-14T16:30:00Z"
    )
    _sample(repository, euc.id, "2026-12-14T16:10:00Z", 1_500_000_000, 500_000_000)
    _sample(repository, euc.id, "2026-12-14T16:20:00Z", 500_000_000, 100_000_000)
    merk = _session(
        repository, merkabah.id, "2026-12-14T18:00:00Z", "2026-12-14T18:30:00Z"
    )
    _sample(repository, merk.id, "2026-12-14T18:10:00Z", 2_000_000_000, 1_000_000_000)
    return eucalipto, merkabah


def _view(repository):
    from mobile_data_monitor.ui.history_view import HistoryView

    return HistoryView(
        repository,
        timezone=TZ,
        now_provider=lambda: datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc),
    )


def test_connection_filter_updates_totals_count_and_can_be_cleared(
    repository, gtk
) -> None:
    eucalipto, merkabah = _seed(repository)
    view = _view(repository)

    dropdown = view.connection_dropdown
    model = dropdown.get_model()
    labels = [model.get_string(index) for index in range(model.get_n_items())]
    assert labels[0] == "All connections"
    assert "eucalipto" in labels
    assert "MERKABAH 1" in labels

    assert view.stats_values["downloaded"].get_text() == "4.000 GB"
    assert view.stats_values["uploaded"].get_text() == "1.600 GB"
    assert view.count_label.get_text() == "2 saved sessions"

    assert view.set_connection_filter(eucalipto.id) is True
    assert view.stats_values["downloaded"].get_text() == "2.000 GB"
    assert view.stats_values["uploaded"].get_text() == "0.600 GB"
    assert view.stats_values["sessions"].get_text() == "1"
    assert view.count_label.get_text() == "1 saved session"

    assert view.set_connection_filter(merkabah.id) is True
    assert view.stats_values["downloaded"].get_text() == "2.000 GB"
    assert view.stats_values["uploaded"].get_text() == "1.000 GB"
    assert view.count_label.get_text() == "1 saved session"

    assert view.set_connection_filter(999) is False
    view.clear_filters()
    assert view.selected_connection_id is None
    assert view.stats_values["downloaded"].get_text() == "4.000 GB"
    assert view.count_label.get_text() == "2 saved sessions"


def test_date_and_time_range_filter_is_local_and_reports_invalid_input(
    repository, gtk
) -> None:
    _seed(repository)
    view = _view(repository)

    view.from_entry.set_text("2026-12-14 10:30")
    view.to_entry.set_text("2026-12-14 12:00")
    selected = view.apply_range()
    assert selected is not None
    assert selected.start_utc_iso == "2026-12-14T15:30:00Z"
    assert selected.end_utc_iso == "2026-12-14T17:00:01Z"
    assert view.stats_values["downloaded"].get_text() == "2.000 GB"
    assert view.stats_values["uploaded"].get_text() == "0.600 GB"
    assert view.count_label.get_text() == "1 saved session"
    assert "10:30" in view.period_label.get_text()

    # Invalid text is rejected without discarding the applied range.
    view.from_entry.set_text("not a date")
    assert view.apply_range() is None
    assert view.filters_status_label.get_visible() is True
    assert view.custom_range is selected
    assert view.stats_values["downloaded"].get_text() == "2.000 GB"

    # Empty both sides is rejected with a hint.
    view.from_entry.set_text("")
    view.to_entry.set_text("")
    assert view.apply_range() is None
    assert "From or To" in view.filters_status_label.get_text()

    # Rows can also be filtered by an open-ended window.
    view.from_entry.set_text("2026-12-14 13:00")
    view.to_entry.set_text("")
    assert view.apply_range() is not None
    assert view.count_label.get_text() == "1 saved session"
    assert view.stats_values["downloaded"].get_text() == "2.000 GB"


def test_connection_and_range_filters_combine_and_period_navigation_resets_range(
    repository, gtk
) -> None:
    eucalipto, merkabah = _seed(repository)
    view = _view(repository)

    view.set_connection_filter(merkabah.id)
    view.from_entry.set_text("2026-12-14 10:30")
    view.to_entry.set_text("2026-12-14 12:00")
    view.apply_range()
    assert view.stats_values["downloaded"].get_text() == "0.000 GB"
    assert view.stats_values["sessions"].get_text() == "0"
    assert view.empty_label.get_visible() is True
    assert "No sessions match" in view.empty_label.get_text()

    view.set_connection_filter(eucalipto.id)
    assert view.stats_values["downloaded"].get_text() == "2.000 GB"
    assert view.count_label.get_text() == "1 saved session"

    # Choosing a Day/Week/Month period leaves the range filter.
    view.select_kind("week")
    assert view.custom_range is None
    assert view.from_entry.get_text() == ""
    assert view.to_entry.get_text() == ""
    assert view.stats_values["downloaded"].get_text() == "2.000 GB"


def test_volume_unit_applies_to_statistics_cards(repository, gtk) -> None:
    _seed(repository)
    view = _view(repository)
    assert view.stats_values["downloaded"].get_text() == "4.000 GB"

    view.set_volume_unit("MB")
    assert view.stats_values["downloaded"].get_text() == "4000.000 MB"
    assert view.stats_values["uploaded"].get_text() == "1600.000 MB"
    assert view.stats_values["total"].get_text() == "5600.000 MB"

    view.set_volume_unit("KB")
    assert view.stats_values["downloaded"].get_text() == "4000000.000 KB"

    view.set_volume_unit("GB")
    assert view.stats_values["downloaded"].get_text() == "4.000 GB"
