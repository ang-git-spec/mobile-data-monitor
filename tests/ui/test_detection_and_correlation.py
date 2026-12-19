"""US8/US9 UI tests: detection settings, baseline display, and correlation view."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from fakes import make_connection, make_session

from mobile_data_monitor.domain.models import SpeedDropEvent, UsageSample
from mobile_data_monitor.services.session_service import LiveSnapshot

pytestmark = pytest.mark.xvfb
TZ = ZoneInfo("America/New_York")


def test_dashboard_shows_baseline_warmup_drop_state_and_link_quality(gtk) -> None:
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    view = DashboardView()
    view.update_from_snapshot(LiveSnapshot(state="monitoring"))
    assert "warming up" in view.baseline_label.get_text()
    assert "0s of 600s" in view.baseline_label.get_text()
    assert view.link_quality_label.get_text() == "Link quality: unavailable"
    assert view.suspected_label.get_visible() is False
    assert view.settings_button.get_sensitive() is False

    view.update_from_snapshot(
        LiveSnapshot(
            state="monitoring",
            baseline_down_mbps=12.4,
            baseline_up_mbps=3.1,
            baseline_observation_seconds=720,
            baseline_sample_count=12,
            suspected_drop=True,
            link_quality=64,
        )
    )
    assert "12.40 Mbps down" in view.baseline_label.get_text()
    assert "3.10 Mbps up" in view.baseline_label.get_text()
    assert "12 samples" in view.baseline_label.get_text()
    assert view.link_quality_label.get_text() == "Link quality: 64 / 100"
    assert view.suspected_label.get_visible() is True
    assert "not a confirmed FUP event" in view.suspected_label.get_text()

    view.update_from_snapshot(LiveSnapshot(state="monitoring", suspected_drop=False))
    assert view.suspected_label.get_visible() is False


def test_dashboard_units_are_user_selectable_and_rerender(gtk) -> None:
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    view = DashboardView()
    view.update_from_snapshot(
        LiveSnapshot(
            state="monitoring",
            rx_bytes=1_500_000_000,
            tx_bytes=500_000_000,
            down_mbps=12.5,
            up_mbps=1.25,
        )
    )
    assert view.downloaded_value.get_text() == "1.500 GB"
    assert view.uploaded_value.get_text() == "0.500 GB"
    assert view.total_value.get_text() == "2.000 GB"
    assert view.download_speed_value.get_text() == "12.50 Mbps"
    assert view.upload_speed_value.get_text() == "1.25 Mbps"

    view.set_units("MB", "Kbps")
    assert view.downloaded_value.get_text() == "1500.000 MB"
    assert view.uploaded_value.get_text() == "500.000 MB"
    assert view.total_value.get_text() == "2000.000 MB"
    assert view.download_speed_value.get_text() == "12500.00 Kbps"
    assert view.upload_speed_value.get_text() == "1250.00 Kbps"

    view.set_units("KB", "Mbps")
    assert view.downloaded_value.get_text() == "1500000.000 KB"
    assert view.download_speed_value.get_text() == "12.50 Mbps"

    with pytest.raises(ValueError):
        view.set_units("TB", None)
    assert view.volume_unit == "KB"


def test_dashboard_settings_button_invokes_callback(gtk) -> None:
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    calls: list[str] = []
    view = DashboardView(on_settings=lambda: calls.append("settings"))
    assert view.settings_button.get_sensitive() is True
    view.settings_button.emit("clicked")
    assert calls == ["settings"]


def test_settings_dialog_values_save_recalibrate_and_reset(gtk) -> None:
    from mobile_data_monitor.ui.settings_dialog import SettingsDialog

    saved: list[tuple[int, int, int]] = []
    recalibrated: list[bool] = []
    resets: list[bool] = []
    confirmations: list[bool] = [False, True]

    dialog = SettingsDialog(
        None,
        threshold_percent=40,
        duration_seconds=90,
        start_day=5,
        on_save=lambda *values: saved.append(values),
        on_recalibrate=lambda: recalibrated.append(True),
        on_reset_cycle=lambda: resets.append(True),
        confirm_reset=lambda: confirmations.pop(0),
    )
    assert dialog.values() == (40, 90, 5, False, "GB", "Mbps")

    dialog.threshold_spin.set_value(60)
    dialog.duration_spin.set_value(180)
    dialog.start_day_spin.set_value(10)
    dialog.show_all_switch.set_active(True)
    dialog.volume_dropdown.set_selected(1)  # MB
    dialog.speed_dropdown.set_selected(1)  # Kbps
    assert dialog.values() == (60, 180, 10, True, "MB", "Kbps")
    assert dialog.save() == (60, 180, 10, True, "MB", "Kbps")
    assert saved == [(60, 180, 10, True, "MB", "Kbps")]

    assert dialog.recalibrate() is True
    assert recalibrated == [True]
    # First reset is declined by the confirmation callback, the second accepted.
    assert dialog.reset_cycle() is False
    assert dialog.reset_cycle() is True
    assert resets == [True]

    unavailable = SettingsDialog(None)
    assert unavailable.recalibrate() is False
    assert unavailable.reset_cycle() is False


def _seed(repository, drop_usages: list[int]) -> None:
    connection = repository.insert_connection(make_connection(id=None))
    session = repository.insert_session(
        make_session(
            id=None,
            connection_id=connection.id,
            state="completed",
            started_at_utc="2026-12-14T10:00:00Z",
            ended_at_utc="2026-12-14T14:00:00Z",
            created_at_utc="2026-12-14T10:00:00Z",
            updated_at_utc="2026-12-14T14:00:00Z",
        )
    )
    repository.insert_usage_sample(
        UsageSample(
            session_id=session.id,
            sampled_at_utc="2026-12-14T14:00:00Z",
            interval_seconds=60,
            rx_bytes_cumulative=9_000_000_000,
            tx_bytes_cumulative=1_000_000_000,
            rx_delta_bytes=9_000_000_000,
            tx_delta_bytes=1_000_000_000,
            down_mbps=10.0,
            up_mbps=1.0,
        )
    )
    for index, usage in enumerate(drop_usages):
        repository.insert_speed_drop(
            SpeedDropEvent(
                session_id=session.id,
                connection_id=connection.id,
                direction="down" if index % 2 == 0 else "up",
                started_at_utc=f"2026-12-14T1{index}:00:00Z",
                observed_mbps=2.0,
                baseline_mbps=10.0,
                cycle_usage_bytes=usage,
                link_quality=70 if index == 0 else None,
                created_at_utc=f"2026-12-14T1{index}:00:00Z",
            )
        )


def test_correlation_view_lists_events_and_labels_the_estimate(repository, gtk) -> None:
    from mobile_data_monitor.ui.correlation_view import CorrelationView

    now = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)
    _seed(repository, [5_000_000_000, 6_000_000_000])
    view = CorrelationView(repository, tz=TZ, now_provider=lambda: now)

    assert "Cumulative usage this cycle: 10.000 GB" == view.cycle_usage_label.get_text()
    assert "Cycle start day 1" in view.cycle_range_label.get_text()
    assert "Insufficient data" in view.estimate_label.get_text()
    assert view.empty_label.get_visible() is False
    first = view.drops_list.get_row_at_index(0)
    assert first is not None
    assert "signal unavailable" in first.get_child().get_text()

    _seed_third = repository.list_speed_drops()
    connection_id = _seed_third[0].connection_id
    session_id = _seed_third[0].session_id
    repository.insert_speed_drop(
        SpeedDropEvent(
            session_id=session_id,
            connection_id=connection_id,
            direction="down",
            started_at_utc="2026-12-14T13:00:00Z",
            observed_mbps=1.5,
            baseline_mbps=10.0,
            cycle_usage_bytes=7_000_000_000,
            created_at_utc="2026-12-14T13:00:00Z",
        )
    )
    view.refresh()
    assert "Estimated threshold range derived from observations" in (
        view.estimate_label.get_text()
    )
    assert "median 6.000 GB" in view.estimate_label.get_text()
    assert view.drops_list.get_row_at_index(2) is not None

    view.set_volume_unit("MB")
    assert "5000.000 MB" in view.estimate_label.get_text()
    assert "median 6000.000 MB" in view.estimate_label.get_text()
    view.set_volume_unit("KB")
    assert "median 6000000.000 KB" in view.estimate_label.get_text()


def test_correlation_view_empty_state(repository, gtk) -> None:
    from mobile_data_monitor.ui.correlation_view import CorrelationView

    now = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)
    view = CorrelationView(repository, tz=TZ, now_provider=lambda: now)
    assert view.empty_label.get_visible() is True
    assert "No suspected speed drops" in view.empty_label.get_text()
    assert "Insufficient data" in view.estimate_label.get_text()
    assert view.cycle_usage_label.get_text() == "Cumulative usage this cycle: 0.000 GB"
