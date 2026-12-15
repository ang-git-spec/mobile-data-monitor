"""US3 hotspot/fiber isolation and host-scope counting tests (T054)."""

from __future__ import annotations

from mobile_data_monitor.services.session_service import SessionService
from fakes import FakeClock, FakeNetworkManager, FakeTrafficSource, make_connection


def _fiber(connection_id: int | None = None):
    return make_connection(
        id=connection_id,
        identity_key="uuid:22222222-2222-2222-2222-222222222222|type:ethernet",
        nm_uuid="22222222-2222-2222-2222-222222222222",
        ssid=None,
        bssid=None,
        interface_name="enp0s31f6",
        device_type="ethernet",
        display_name="Home fiber",
    )


def _hotspot(connection_id: int | None = None):
    return make_connection(
        id=connection_id,
        identity_key="uuid:11111111-1111-1111-1111-111111111111|ssid:Phone",
        ssid="Phone",
        interface_name="wlan0",
        device_type="wifi",
        display_name="Phone hotspot",
    )


def test_only_the_designated_hotspot_interface_is_read_and_counted(repository) -> None:
    clock = FakeClock()
    hotspot = repository.insert_connection(_hotspot())
    fiber = repository.insert_connection(_fiber())

    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={
            "wlan0": (1_000, 2_000),
            "enp0s31f6": (9_000_000_000, 8_000_000_000),
        },
        steps_by_interface={
            "wlan0": (250_000, 125_000),
            "enp0s31f6": (1_000_000_000, 1_000_000_000),
        },
    )
    network_manager = FakeNetworkManager(
        [hotspot, fiber], default_route_id=fiber.id
    )
    service = SessionService(
        repository, source, clock, network_manager=network_manager
    )
    network_manager.watch(lambda: service.on_network_change())

    service.start(hotspot)
    for _ in range(5):
        clock.advance(1)
        snapshot = service.tick()

    assert source.interfaces_read == ["wlan0"] * 6
    assert "enp0s31f6" not in source.interfaces_read
    assert snapshot.rx_bytes == 1_250_000
    assert snapshot.tx_bytes == 625_000
    assert snapshot.total_bytes == 1_875_000
    assert snapshot.duration_seconds == 5

    # The fiber link's counters are enormous but are never summed into the hotspot.
    assert snapshot.total_bytes < 2_000_000


def test_fiber_remains_excluded_and_never_a_hotspot_candidate(repository) -> None:
    hotspot = repository.insert_connection(_hotspot())
    fiber = repository.insert_connection(_fiber())

    assert hotspot.device_type == "wifi"
    assert fiber.device_type == "ethernet"
    assert fiber.ssid is None
    assert fiber.identity_key.endswith("|type:ethernet")

    # No session can start on the wired connection through a hotspot selector, and
    # the selector's exclusion reason is explicit for UI copy.
    from mobile_data_monitor.services.network_manager import (
        ConnectionInfo,
        hotspot_suggestions,
    )

    wifi_info = ConnectionInfo(
        connection_id=hotspot.id,
        display_name=hotspot.display_name,
        device_type="wifi",
        interface_name=hotspot.interface_name,
        nm_uuid=hotspot.nm_uuid,
        ssid=hotspot.ssid,
        bssid=hotspot.bssid,
        state="available",
        is_hotspot_candidate=True,
    )
    fiber_info = ConnectionInfo(
        connection_id=fiber.id,
        display_name=fiber.display_name,
        device_type="ethernet",
        interface_name=fiber.interface_name,
        nm_uuid=fiber.nm_uuid,
        state="available",
        is_default_route=True,
    )
    suggestions = hotspot_suggestions([wifi_info, fiber_info])
    assert [item.connection.connection_id for item in suggestions] == [hotspot.id]
    assert fiber_info.is_excluded is True
    assert fiber_info.exclusion_reason is not None


def test_counters_are_never_summed_across_simultaneous_links(repository) -> None:
    clock = FakeClock()
    hotspot = repository.insert_connection(_hotspot())
    repository.insert_connection(_fiber())

    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={
            "wlan0": (0, 0),
            "enp0s31f6": (0, 0),
        },
        steps_by_interface={
            "wlan0": (100, 10),
            "enp0s31f6": (10_000, 10_000),
        },
    )
    network_manager = FakeNetworkManager([hotspot])
    service = SessionService(
        repository, source, clock, network_manager=network_manager
    )
    service.start(hotspot)

    clock.advance(1)
    snapshot = service.tick()

    assert snapshot.rx_bytes == 100
    assert snapshot.tx_bytes == 10
    assert snapshot.total_bytes == 110
