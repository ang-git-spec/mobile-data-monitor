"""US2 history pagination, detail, and confirmed deletion UI tests."""

from __future__ import annotations

import pytest

from fakes import make_connection, make_session

pytestmark = pytest.mark.xvfb


def test_history_is_paged_and_detail_panel_renders(repository, gtk) -> None:
    from mobile_data_monitor.ui.history_view import HistoryView

    connection = repository.insert_connection(make_connection(id=None))
    ids = []
    for index in range(120):
        session = repository.insert_session(
            make_session(
                id=None,
                connection_id=connection.id,
                state="completed",
                started_at_utc=f"2026-12-{1 + index // 24:02d}T{index % 24:02d}:00:00Z",
                ended_at_utc=f"2026-12-{1 + index // 24:02d}T{index % 24:02d}:10:00Z",
                duration_seconds=600,
                rx_bytes=1_000_000_000,
                tx_bytes=500_000_000,
            )
        )
        ids.append(session.id)

    view = HistoryView(repository)
    assert view.model.total_items == 120
    assert view.model.loaded_items == 50
    assert view.more_button.get_visible() is True

    assert view.model.load_more() == 50
    assert view.model.loaded_items == 100
    assert view.model.load_more() == 20
    assert view.model.loaded_items == 120
    assert view.more_button.get_visible() is False

    detail = view.show_session(ids[0])
    assert detail is not None
    assert view.detail_values["connection"].get_text() == "Phone hotspot"
    assert view.detail_values["duration"].get_text() == "00:10:00"
    assert view.detail_values["total"].get_text() == "1.500 GB"
    assert view.detail_values["interruption"].get_text() == "Continuous"

    # Confirmation is required and a cancelled confirmation deletes nothing.
    assert view.request_delete(ids[0], confirm_callback=lambda _summary: False) is False
    assert repository.get_session(ids[0]) is not None

    assert view.request_delete(ids[0], confirm_callback=lambda _summary: True) is True
    assert repository.get_session(ids[0]) is None
    assert view.model.total_items == 119


def test_history_empty_state_is_clear(repository, gtk) -> None:
    from mobile_data_monitor.ui.history_view import HistoryView

    view = HistoryView(repository)
    assert view.model.total_items == 0
    assert view.empty_label.get_visible() is True
    assert "No sessions saved yet" in view.empty_label.get_text()
    assert view.list_view.get_visible() is False


def test_history_rows_and_details_show_the_session_identifier(repository, gtk) -> None:
    from mobile_data_monitor.ui.history_view import HistoryView

    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc="2026-12-14T16:10:00Z",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:10:00Z",
            duration_seconds=600,
            rx_bytes=1_000_000_000,
            tx_bytes=500_000_000,
        )
    )
    view = HistoryView(repository)
    summary = repository.list_session_summaries(limit=1)[0]
    assert summary.session_label == f"Session #{session.id}"
    assert view._row_values(summary)[0] == f"Session #{session.id}"

    view.show_session(session.id)
    assert view.detail_values["session"].get_text() == f"Session #{session.id}"
    assert view.detail_values["downloaded"].get_text() == "1.000 GB"

    view.clear_detail()
    assert view.detail_values["session"].get_text() == "—"


def test_session_details_show_drop_signal_and_cycle_usage(repository, gtk) -> None:
    from mobile_data_monitor.domain.models import SpeedDropEvent
    from mobile_data_monitor.ui.history_view import HistoryView

    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc="2026-12-14T16:30:00Z",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:30:00Z",
            duration_seconds=1_800,
            rx_bytes=5_000_000_000,
            tx_bytes=1_000_000_000,
        )
    )
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=session.id,
            connection_id=connection.id,
            direction="down",
            started_at_utc="2026-12-14T16:10:00Z",
            observed_mbps=2.0,
            baseline_mbps=10.0,
            cycle_usage_bytes=5_000_000_000,
            link_quality=73,
            created_at_utc="2026-12-14T16:10:00Z",
        )
    )

    view = HistoryView(repository)
    view.show_session(session.id)
    text = view.drops_value.get_text()
    assert "signal 73" in text
    assert "5.000 GB at drop" in text
    assert "suspected" in text

    view.set_volume_unit("MB")
    assert "5000.000 MB at drop" in view.drops_value.get_text()


def test_session_details_show_unavailable_signal(repository, gtk) -> None:
    from mobile_data_monitor.domain.models import SpeedDropEvent
    from mobile_data_monitor.ui.history_view import HistoryView

    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T16:00:00Z",
            ended_at_utc="2026-12-14T16:10:00Z",
            created_at_utc="2026-12-14T16:00:00Z",
            updated_at_utc="2026-12-14T16:10:00Z",
        )
    )
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=session.id,
            connection_id=connection.id,
            direction="up",
            started_at_utc="2026-12-14T16:05:00Z",
            observed_mbps=0.5,
            baseline_mbps=5.0,
            cycle_usage_bytes=0,
            created_at_utc="2026-12-14T16:05:00Z",
        )
    )
    view = HistoryView(repository)
    view.show_session(session.id)
    assert "signal unavailable" in view.drops_value.get_text()
