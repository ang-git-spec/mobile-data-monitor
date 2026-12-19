"""US3 explicit connection selector and route-warning UI tests."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.xvfb


def test_selector_never_auto_selects_and_marks_excluded_connections(gtk) -> None:
    from mobile_data_monitor.services.network_manager import ConnectionInfo
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    wifi = ConnectionInfo(
        connection_id=1,
        display_name="Phone hotspot",
        device_type="wifi",
        interface_name="wlan0",
        nm_uuid="11111111-1111-1111-1111-111111111111",
        ssid="Phone",
        bssid="AA:BB:CC:DD:EE:FF",
        state="available",
        is_default_route=False,
        is_hotspot_candidate=True,
    )
    fiber = ConnectionInfo(
        connection_id=2,
        display_name="Home fiber",
        device_type="ethernet",
        interface_name="enp0s31f6",
        nm_uuid="22222222-2222-2222-2222-222222222222",
        state="available",
        is_default_route=True,
    )

    view = DashboardView()
    view.set_connections([wifi, fiber])
    selector = view.connection_selector

    assert selector.selected_connection is None
    assert selector.designate_button.get_sensitive() is False
    assert "advisory and unconfirmed" in selector.suggestion_label.get_text()
    assert "Wired" in selector.host_scope_label.get_text()
    assert "Home fiber" in selector.excluded_label.get_text()
    assert "Excluded from hotspot candidacy" in view.excluded_label.get_text()

    selector.dropdown.set_selected(1)
    assert selector.selected_connection == wifi
    assert selector.designate_button.get_sensitive() is True

    view.set_default_route_warning(fiber, designated_id=wifi.connection_id)
    assert view.route_warning_label.get_visible() is True
    assert "default route is Home fiber" in view.route_warning_label.get_text()

    view.set_default_route_warning(wifi, designated_id=wifi.connection_id)
    assert view.route_warning_label.get_visible() is False


def test_designate_button_reports_explicit_choice(gtk) -> None:
    from mobile_data_monitor.services.network_manager import ConnectionInfo
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    chosen = []
    wifi = ConnectionInfo(
        connection_id=5,
        display_name="Phone",
        device_type="wifi",
        interface_name="wlan0",
        ssid="Phone",
        state="available",
        is_hotspot_candidate=True,
    )
    view = DashboardView(on_designate=chosen.append)
    view.set_connections([wifi])
    view.connection_selector.dropdown.set_selected(1)
    view.connection_selector.designate_button.emit("clicked")
    assert chosen == [wifi]


def test_show_all_interfaces_is_off_by_default_and_warns_when_enabled(gtk) -> None:
    from mobile_data_monitor.services.network_manager import (
        ConnectionInfo,
        NetworkManagerAdapter,
    )
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    fiber = ConnectionInfo(
        connection_id=2,
        display_name="Home fiber",
        device_type="ethernet",
        interface_name="enp0s31f6",
        state="available",
    )
    view = DashboardView()
    view.set_connections([fiber])
    selector = view.connection_selector
    selector.dropdown.set_selected(1)

    assert selector.selected_connection == fiber
    assert selector.designate_button.get_sensitive() is False
    assert "excluded from hotspot candidacy" in selector.excluded_label.get_text()

    view.set_show_all_interfaces(True)
    assert selector.designate_button.get_sensitive() is True
    assert "Advanced" in selector.excluded_label.get_text()
    assert "counting still uses only that interface" in (
        selector.excluded_label.get_text()
    )

    # The adapter flag never turns a non-Wi-Fi interface into a hotspot suggestion.
    adapter = NetworkManagerAdapter()
    assert adapter.show_all_interfaces is False
    adapter.set_show_all_interfaces(True)
    assert adapter.show_all_interfaces is True
    assert fiber.is_hotspot_candidate is False


def test_designation_warns_that_non_hotspot_traffic_may_be_counted(gtk) -> None:
    from mobile_data_monitor.services.network_manager import ConnectionInfo
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    wifi = ConnectionInfo(
        connection_id=1,
        display_name="Phone hotspot",
        device_type="wifi",
        interface_name="wlan0",
        state="available",
        is_hotspot_candidate=True,
    )
    fiber = ConnectionInfo(
        connection_id=2,
        display_name="Home fiber",
        device_type="ethernet",
        interface_name="enp0s31f6",
        state="available",
    )
    view = DashboardView()
    view.set_connections([wifi, fiber])
    selector = view.connection_selector

    assert selector.designation_warning_label.get_visible() is False

    selector.dropdown.set_selected(1)
    assert selector.designation_warning_label.get_visible() is True
    assert "non-hotspot traffic may be counted" in (
        selector.designation_warning_label.get_text()
    )

    # Even an excluded interface may be designated in the advanced mode, but the
    # warning becomes explicit about it not being a confirmed hotspot.
    view.set_show_all_interfaces(True)
    selector.dropdown.set_selected(2)
    assert "not a confirmed phone hotspot" in (
        selector.designation_warning_label.get_text()
    )
    assert "non-hotspot traffic may be counted" in (
        selector.designation_warning_label.get_text()
    )


def test_host_scope_copy_names_other_hotspot_devices_as_out_of_scope(gtk) -> None:
    from mobile_data_monitor.ui.dashboard_view import DashboardView

    view = DashboardView()
    copy = view.connection_selector.host_scope_label.get_text()
    assert "this computer" in copy
    assert "other phones, tablets, or computers" in copy
    assert "out of scope" in copy
