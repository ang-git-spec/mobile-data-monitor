"""US3 NetworkManager property mapping contract tests (T053)."""

from __future__ import annotations

import json
from pathlib import Path

from mobile_data_monitor.services.network_manager import (
    ConnectionInfo,
    NetworkManagerAdapter,
    connection_info_from_snapshot,
    decode_ssid,
    hotspot_suggestions,
    is_excluded_device_type,
    map_device_state,
    map_device_type,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "networkmanager"


def _load(name: str) -> dict[str, object]:
    with (FIXTURES / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def test_recorded_wifi_fixture_maps_to_domain_connection() -> None:
    info = connection_info_from_snapshot(_load("wifi_active.json"))
    assert info.display_name == "Phone hotspot"
    assert info.device_type == "wifi"
    assert info.interface_name == "wlan0"
    assert info.nm_uuid == "11111111-1111-1111-1111-111111111111"
    assert info.ssid == "Phone"
    assert info.bssid == "AA:BB:CC:DD:EE:FF"
    assert info.state == "available"
    assert info.is_default_route is True
    assert info.is_hotspot_candidate is True
    assert info.link_quality == 78
    assert info.identity_key == (
        "uuid:11111111-1111-1111-1111-111111111111|ssid:Phone"
    )


def test_recorded_ethernet_fixture_maps_and_is_never_a_candidate() -> None:
    info = connection_info_from_snapshot(_load("ethernet_active.json"))
    assert info.device_type == "ethernet"
    assert info.ssid is None
    assert info.bssid is None
    assert info.link_quality is None
    assert info.is_default_route is False
    assert info.is_hotspot_candidate is False
    assert info.is_excluded is True
    assert "wired" in info.exclusion_reason
    assert info.identity_key == (
        "uuid:22222222-2222-2222-2222-222222222222|type:ethernet"
    )


def test_dbus_value_decoding_and_numeric_mapping() -> None:
    assert decode_ssid([0x50, 0x68, 0x6F, 0x6E, 0x65]) == "Phone"
    assert decode_ssid(b"Phone") == "Phone"
    assert decode_ssid("Телефон") == "Телефон"
    assert decode_ssid(None) is None

    assert map_device_type(2) == "wifi"
    assert map_device_type(1) == "ethernet"
    assert map_device_type(29) == "other"
    assert map_device_type("802-11-wireless") == "wifi"
    assert map_device_state(100) == "available"
    assert map_device_state(30) == "unavailable"
    assert map_device_state("activated") == "available"
    assert map_device_state(None) == "unknown"
    # Connecting states are not disconnections; treating them as unavailable
    # left the UI stuck on "Paused - hotspot unavailable".
    for connecting in (40, 50, 60, 70, 80, 90):
        assert map_device_state(connecting) == "available"
    for disconnected in (20, 110, 120):
        assert map_device_state(disconnected) == "unavailable"
    assert map_device_state(0) == "unknown"

    assert is_excluded_device_type(1) is True
    assert is_excluded_device_type(2) is False
    assert is_excluded_device_type("vpn") is True
    assert is_excluded_device_type("loopback") is True


def test_missing_optional_properties_are_unknown_not_errors() -> None:
    info = connection_info_from_snapshot(
        {
            "connection": {
                "device_type": 2,
                "interface_name": "wlan9",
                "display_name": "Unknown Wi-Fi",
            }
        }
    )
    assert isinstance(info, ConnectionInfo)
    assert info.state == "unknown"
    assert info.nm_uuid is None
    assert info.ssid is None
    assert info.link_quality is None
    assert info.is_hotspot_candidate is True


def test_suggestions_are_wifi_only_and_always_unconfirmed() -> None:
    wifi = connection_info_from_snapshot(_load("wifi_active.json"))
    ethernet = connection_info_from_snapshot(_load("ethernet_active.json"))
    suggestions = hotspot_suggestions([wifi, ethernet])
    assert len(suggestions) == 1
    assert suggestions[0].connection is wifi
    assert suggestions[0].unconfirmed is True
    assert "unconfirmed" in suggestions[0].reason.lower()


def test_fixture_adapter_persists_and_refreshes_connection_metadata(repository) -> None:
    snapshots = [_load("wifi_active.json")]
    adapter = NetworkManagerAdapter(repository=repository, snapshots=snapshots)

    connections = adapter.refresh()
    assert len(connections) == 1
    first = connections[0]
    assert first.connection_id is not None
    stored = repository.get_connection(first.connection_id)
    assert stored is not None
    assert stored.first_seen_at_utc
    assert stored.last_seen_at_utc >= stored.first_seen_at_utc

    adapter.refresh()
    refreshed = adapter.get_connection(first.connection_id)
    assert refreshed is not None
    assert refreshed.connection_id == first.connection_id
    assert repository.count_sessions() == 0
    assert len(repository.list_connections()) == 1
    assert adapter.is_default_route(first.connection_id) is True
    assert adapter.get_link_quality(first.connection_id) == 78
