"""US3 identity normalization, matching order, and confirmation tests (T052)."""

from __future__ import annotations

import pytest

from mobile_data_monitor.services.repository import (
    ConnectionConfirmationRequired,
    IdentityError,
    compute_identity_key,
    identity_candidates,
    is_provisional_identity,
    normalize_bssid,
    normalize_nm_uuid,
)
from fakes import make_connection


def test_uuid_is_lowercased_and_ssid_stays_exact_utf8() -> None:
    key = compute_identity_key(
        nm_uuid="AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE",
        ssid="Телефон",
        bssid="aa:bb:cc:dd:ee:ff",
    )
    assert key == (
        "uuid:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee|ssid:Телефон"
    )
    assert normalize_nm_uuid("  ABC-123  ") == "abc-123"
    assert normalize_nm_uuid(None) is None
    assert normalize_nm_uuid("") is None


def test_bssid_normalization_accepts_common_separators() -> None:
    assert normalize_bssid("aa:bb:cc:dd:ee:ff") == "AA:BB:CC:DD:EE:FF"
    assert normalize_bssid("AA-BB-CC-DD-EE-FF") == "AA:BB:CC:DD:EE:FF"
    assert normalize_bssid("aabbccddeeff") == "AA:BB:CC:DD:EE:FF"
    with pytest.raises(IdentityError):
        normalize_bssid("not-a-mac")


def test_delimiters_inside_components_are_percent_encoded() -> None:
    key = compute_identity_key(
        nm_uuid="U",
        ssid="Phone|5G:50%",
        bssid="AA:BB:CC:DD:EE:FF",
    )
    assert key == "uuid:u|ssid:Phone%7C5G%3A50%25"

    provisional = compute_identity_key(
        device_type="other",
        display_name="Home|Router:5G%",
    )
    assert provisional == "type:other|name:Home%7CRouter%3A5G%25"


def test_documented_fallback_order_and_null_omission() -> None:
    assert compute_identity_key(
        ssid="Phone", bssid="AA:BB:CC:DD:EE:FF", device_type="wifi"
    ) == "ssid:Phone|bssid:AA:BB:CC:DD:EE:FF"

    assert compute_identity_key(
        nm_uuid="ABCDEF", ssid=None, device_type="ethernet", display_name="Fiber"
    ) == "uuid:abcdef|type:ethernet"

    assert compute_identity_key(
        device_type="wifi", display_name="Phone hotspot"
    ) == "type:wifi|name:Phone hotspot"
    assert is_provisional_identity("type:wifi|name:Phone hotspot") is True
    assert is_provisional_identity("ssid:Phone|bssid:AA:BB:CC:DD:EE:FF") is False

    candidates = identity_candidates(
        nm_uuid="U",
        ssid="Phone",
        bssid="AA:BB:CC:DD:EE:FF",
        device_type="wifi",
        display_name="Phone hotspot",
    )
    assert candidates == [
        "uuid:u|ssid:Phone",
        "ssid:Phone|bssid:AA:BB:CC:DD:EE:FF",
        "uuid:u|type:wifi",
        "type:wifi|name:Phone hotspot",
    ]


def test_interface_name_alone_is_never_an_identity() -> None:
    with pytest.raises(IdentityError):
        compute_identity_key(interface_name="wlan0")
    with pytest.raises(IdentityError):
        identity_candidates(interface_name="wlan0")


def test_ambiguous_matching_requires_confirmation_and_does_not_merge(repository) -> None:
    first = repository.insert_connection(
        make_connection(
            id=None,
            identity_key="ssid:Phone|bssid:AA:BB:CC:DD:EE:FF",
            nm_uuid=None,
            ssid="Phone",
            bssid="AA:BB:CC:DD:EE:FF",
            display_name="Phone AP",
        )
    )
    second = repository.insert_connection(
        make_connection(
            id=None,
            identity_key="type:wifi|name:Phone hotspot",
            nm_uuid=None,
            ssid=None,
            bssid=None,
            display_name="Phone hotspot",
        )
    )

    match = repository.match_connection(
        ssid="Phone", bssid="AA:BB:CC:DD:EE:FF", device_type="wifi", display_name="Phone hotspot"
    )
    assert match.ambiguous is True
    assert match.requires_confirmation is True
    assert match.connection is None
    assert {candidate.id for candidate in match.candidates} == {first.id, second.id}

    with pytest.raises(ConnectionConfirmationRequired):
        repository.record_connection_observation(
            ssid="Phone",
            bssid="AA:BB:CC:DD:EE:FF",
            device_type="wifi",
            display_name="Phone hotspot",
            confirmed=False,
        )
    assert repository.get_connection_by_identity("ssid:Phone|bssid:AA:BB:CC:DD:EE:FF") == first
    assert repository.get_connection_by_identity("type:wifi|name:Phone hotspot") == second


def test_provisional_collision_requires_confirmation_without_merging_metadata(repository) -> None:
    with pytest.raises(ConnectionConfirmationRequired):
        repository.record_connection_observation(
            device_type="wifi",
            display_name="Phone hotspot",
            interface_name="wlan0",
        )

    stored = repository.record_connection_observation(
        device_type="wifi",
        display_name="Phone hotspot",
        interface_name="wlan0",
        confirmed=True,
    )
    assert repository.is_identity_confirmed(stored.identity_key) is True
    assert stored.interface_name == "wlan0"

    repository.record_connection_observation(
        device_type="wifi",
        display_name="Phone hotspot",
        interface_name="wlan1",
        confirmed=False,
    )
    assert repository.requires_confirmation(stored.identity_key) is True
    assert repository.get_connection(stored.id).interface_name == "wlan0"
