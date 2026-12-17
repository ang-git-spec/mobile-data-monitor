"""US3 outage, reconnect, route-change, and confirmation tests (T055)."""

from __future__ import annotations

from mobile_data_monitor.services.session_service import SessionService
from fakes import FakeClock, FakeNetworkManager, FakeNotifier, FakeTrafficSource, make_connection


def _hotspot(connection_id: int | None = None):
    return make_connection(
        id=connection_id,
        identity_key="uuid:11111111-1111-1111-1111-111111111111|ssid:Phone",
        ssid="Phone",
        bssid="AA:BB:CC:DD:EE:FF",
        interface_name="wlan0",
        device_type="wifi",
        display_name="Phone hotspot",
    )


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


def _replacement(connection_id: int | None = None):
    return make_connection(
        id=connection_id,
        identity_key="uuid:33333333-3333-3333-3333-333333333333|ssid:Other",
        nm_uuid="33333333-3333-3333-3333-333333333333",
        ssid="Other",
        bssid="11:22:33:44:55:66",
        interface_name="wlan0",
        device_type="wifi",
        display_name="Other hotspot",
    )


def _build(repository, clock, hotspot, source, notifier=None):
    network_manager = FakeNetworkManager([hotspot], default_route_id=hotspot.id)
    service = SessionService(
        repository,
        source,
        clock,
        notifier=notifier,
        network_manager=network_manager,
    )
    network_manager.watch(lambda: service.on_network_change())
    return service, network_manager


def test_disconnect_pauses_immediately_and_never_falls_back_to_fiber(repository) -> None:
    clock = FakeClock()
    hotspot = repository.insert_connection(_hotspot())
    fiber = repository.insert_connection(_fiber())
    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={
            "wlan0": (0, 0),
            "enp0s31f6": (0, 0),
        },
        steps_by_interface={
            "wlan0": (250_000, 125_000),
            "enp0s31f6": (1_000_000, 1_000_000),
        },
    )
    notifier = FakeNotifier()
    service, network_manager = _build(repository, clock, hotspot, source, notifier)
    network_manager.connections.append(fiber)
    network_manager.availability[fiber.id] = True

    service.start(hotspot)
    for _ in range(4):
        clock.advance(1)
        service.tick()
    assert service.get_snapshot().rx_bytes == 1_000_000
    reads_before = len(source.interfaces_read)

    network_manager.mark_unavailable(hotspot.id)
    paused = service.get_snapshot()
    assert paused.state == "paused"
    assert paused.connection_available is False
    assert paused.rx_bytes == 1_000_000
    assert len(source.interfaces_read) == reads_before
    assert notifier.notifications[-1]["kind"] == "connection_lost"

    clock.advance(2)
    paused_after_two_seconds = service.tick()
    assert paused_after_two_seconds.state == "paused"
    assert len(source.interfaces_read) == reads_before
    assert "enp0s31f6" not in source.interfaces_read
    assert paused_after_two_seconds.rx_bytes == 1_000_000


def test_same_identity_reconnect_resumes_without_losing_totals(repository) -> None:
    clock = FakeClock()
    hotspot = repository.insert_connection(_hotspot())
    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={"wlan0": (0, 0)},
        steps_by_interface={"wlan0": (250_000, 125_000)},
    )
    service, network_manager = _build(repository, clock, hotspot, source)
    started = service.start(hotspot)
    clock.advance(1)
    service.tick()
    clock.advance(1)
    service.tick()
    total_before = service.get_snapshot().total_bytes

    network_manager.mark_unavailable(hotspot.id)
    clock.advance(5)
    assert service.get_snapshot().state == "paused"

    network_manager.mark_available(hotspot.id)
    resumed = service.get_snapshot()
    assert resumed.state == "monitoring"
    assert resumed.connection_available is True
    assert resumed.total_bytes == total_before

    gaps = repository.list_gaps(started.session_id)
    assert [gap.kind for gap in gaps] == ["connection"]
    assert gaps[0].duration_seconds == 5

    clock.advance(1)
    rebased = service.tick()
    assert rebased.total_bytes == total_before
    clock.advance(1)
    continued = service.tick()
    assert continued.total_bytes == total_before + 375_000


def test_different_identity_stays_paused_until_explicit_confirmation(repository) -> None:
    clock = FakeClock()
    hotspot = repository.insert_connection(_hotspot())
    replacement = repository.insert_connection(_replacement())
    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={"wlan0": (0, 0)},
        steps_by_interface={"wlan0": (250_000, 125_000)},
    )
    service, network_manager = _build(repository, clock, hotspot, source)
    started = service.start(hotspot)
    clock.advance(1)
    service.tick()
    total_before = service.get_snapshot().total_bytes

    network_manager.mark_unavailable(hotspot.id)
    network_manager.add_connection(replacement)

    pending = service.pending_connection_change
    assert pending is not None
    assert pending.identity_key != hotspot.identity_key
    assert service.get_snapshot().state == "paused"

    # A replacement on the same interface does not resume automatically.
    clock.advance(2)
    still_paused = service.tick()
    assert still_paused.state == "paused"
    assert still_paused.total_bytes == total_before
    assert "wlan0" in source.interfaces_read  # only the original designated reads

    confirmed = service.confirm_connection_change(replacement)
    assert confirmed.state == "monitoring"
    assert confirmed.total_bytes == total_before

    gap_notes = [gap.note for gap in repository.list_gaps(started.session_id)]
    assert any("connection changed to Other hotspot" in (note or "") for note in gap_notes)

    clock.advance(1)
    continued = service.tick()
    assert continued.total_bytes == total_before + 375_000


def test_default_route_change_warns_without_pausing_the_designated_hotspot(
    repository,
) -> None:
    clock = FakeClock()
    hotspot = repository.insert_connection(_hotspot())
    fiber = repository.insert_connection(_fiber())
    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={"wlan0": (0, 0), "enp0s31f6": (0, 0)},
        steps_by_interface={"wlan0": (100, 10), "enp0s31f6": (1000, 1000)},
    )
    service, network_manager = _build(repository, clock, hotspot, source)
    network_manager.connections.append(fiber)
    network_manager.availability[fiber.id] = True

    service.start(hotspot)
    network_manager.set_default_route(fiber.id)
    clock.advance(1)
    snapshot = service.tick()

    assert snapshot.state == "monitoring"
    assert snapshot.rx_bytes == 100
    assert network_manager.is_default_route(fiber.id) is True
    assert network_manager.is_default_route(hotspot.id) is False
    assert source.interfaces_read == ["wlan0", "wlan0"]


class _StateOnlyNetworkManager:
    """NetworkManager double that exposes only a connection state string."""

    def __init__(self, items) -> None:
        self.items = list(items)

    def list_connections(self):
        return list(self.items)


def test_unknown_device_state_does_not_block_counting(repository) -> None:
    from types import SimpleNamespace

    clock = FakeClock()
    hotspot = repository.insert_connection(_hotspot())
    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={"wlan0": (0, 0)},
        steps_by_interface={"wlan0": (250_000, 125_000)},
    )
    item = SimpleNamespace(
        identity_key=hotspot.identity_key,
        interface_name="wlan0",
        state="unknown",
    )
    service = SessionService(
        repository,
        source,
        clock,
        network_manager=_StateOnlyNetworkManager([item]),
    )
    service.start(hotspot)
    clock.advance(1)
    snapshot = service.tick()
    # Only a genuinely unavailable/disconnected connection may pause counting.
    assert snapshot.state == "monitoring"
    assert snapshot.connection_available is True


def test_switching_to_a_new_hotspot_persists_and_confirms_mid_session(
    repository,
) -> None:
    clock = FakeClock()
    first = repository.insert_connection(_hotspot())
    eucalipto = repository.insert_connection(
        make_connection(
            id=None,
            identity_key="uuid:44444444-4444-4444-4444-444444444444|ssid:eucalipto",
            nm_uuid="44444444-4444-4444-4444-444444444444",
            ssid="eucalipto",
            bssid="AA:BB:CC:DD:EE:11",
            interface_name="wlan0",
            display_name="eucalipto",
        )
    )
    source = FakeTrafficSource(
        clock=clock,
        counters_by_interface={"wlan0": (100_000, 50_000)},
        steps_by_interface={"wlan0": (250_000, 125_000)},
    )
    service = SessionService(repository, source, clock)
    started = service.start(first)
    repository.set_designated_connection(first.id)
    clock.advance(1)
    service.tick()

    paused = service.request_connection_change(eucalipto)
    assert paused.state == "paused"
    assert service.pending_connection_change.id == eucalipto.id

    # Explicit confirmation switches the counted interface without mixing counters.
    confirmed = service.confirm_connection_change(eucalipto)
    assert confirmed.state == "monitoring"
    assert confirmed.connection_id == eucalipto.id
    repository.set_designated_connection(eucalipto.id)
    assert repository.get_designated_connection().id == eucalipto.id
    stored = repository.get_session(started.session_id)
    assert stored.connection_id == eucalipto.id

    clock.advance(1)
    continued = service.tick()
    assert continued.state == "monitoring"
    assert continued.connection_available is True
