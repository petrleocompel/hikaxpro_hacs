"""Follow fields arriving late on existing platform listeners, without I/O."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from .ha_platforms import load_platforms

modules = load_platforms()
model = modules.model
DOMAIN = modules.const.DOMAIN


@pytest.fixture
def setup():
    listeners = []
    cleanup = []
    entities = {}
    registry = Mock()

    def subscribe(listener):
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    def add(items, *_args):
        for item in items:
            assert item.unique_id not in entities, "duplicate registration"
            entities[item.unique_id] = item

    coordinator = SimpleNamespace(
        last_update_success=True, zones={}, devices={}, remotes={}, repeaters={},
        keypads={}, extensions={}, sirens={}, hub_batteries=[], host_status_node=None,
        ac_power_status=None, device_name="Example", mac="001122334455", device_model="AX",
        async_request_refresh=AsyncMock(), async_add_listener=subscribe,
    )
    entry = SimpleNamespace(entry_id="entry", async_on_unload=cleanup.append)
    hass = SimpleNamespace(data={DOMAIN: {"entry": {modules.const.DATA_COORDINATOR: coordinator}}})
    with patch.object(modules.sensor.dr, "async_get", return_value=registry):
        for platform in (modules.sensor, modules.binary):
            asyncio.run(platform.async_setup_entry(hass, entry, add))

        def update():
            for listener in list(listeners):
                listener()

        yield coordinator, entities, update, registry
        for unsubscribe in cleanup:
            unsubscribe()
        assert not listeners
        coordinator.async_request_refresh.assert_not_called()


def test_staggered_zone_discovery_respects_coordinator_and_registry(setup):
    coordinator, entities, update, registry = setup
    baseline = set(entities)
    coordinator.zones[0] = model.Zone.from_dict({
        "id": 0, "status": "online", "detectorType": "magnetShockDetector",
        "MagnetShockCurrentStatus": {"magnetOpenStatus": False},
    })
    coordinator.last_update_success = False
    update()
    assert set(entities) == baseline
    coordinator.last_update_success = True
    update()
    assert set(entities) - baseline == {"entry-magnet-open-0", "entry-status-0"}
    writes = registry.async_get_or_create.call_count
    assert writes > 0
    coordinator.zones[0].magnet_shock_current_status.magnet_tilt_status = False
    coordinator.zones[0].humidity = 0
    update()
    assert "entry-magnet-tilt-0" in entities and "entry-humid-0" in entities
    coordinator.zones[0].humidity = 20
    update()
    assert registry.async_get_or_create.call_count == writes
    assert entities["entry-humid-0"].native_value == 20
    for detector in ("magneticContact", "wirelessExternalMagnetDetector"):
        coordinator.zones[7] = model.Zone.from_dict({
            "id": 7, "status": "online", "detectorType": detector, "magnetOpenStatus": False,
        })
        update()
    assert entities["entry-magnet-7"].unique_id == "entry-magnet-7"


def test_late_peripherals_hub_battery_and_optional_fields(setup):
    coordinator, entities, update, _ = setup
    before = set(entities)
    coordinator.hub_batteries = [{"id": 0, "percent": 0}]
    coordinator.repeaters[0] = model.Repeater.from_dict({"id": 0, "status": "online"})
    coordinator.keypads[0] = model.Keypad.from_dict({"id": 0, "status": "online"})
    coordinator.sirens[0] = model.Siren.from_dict({"id": 0, "status": "off"})
    coordinator.last_update_success = False
    update()
    assert before == set(entities)
    coordinator.last_update_success = True
    update()
    expected = {"entry-hub-battery-0", "entry-repeater-0-online",
                "entry-keypad-0-online", "entry-siren-0-sounding"}
    assert expected <= entities.keys()
    coordinator.hub_batteries[0]["voltage"] = 12
    coordinator.keypads[0].tamper_evident = False
    coordinator.repeaters[0].charge = "normal"
    update()
    assert {"entry-hub-battery-voltage-0", "entry-keypad-0-tamper",
            "entry-repeater-0-battery-low"} <= entities.keys()
    known = entities.copy()
    coordinator.hub_batteries = []
    coordinator.sirens.clear()
    update()
    coordinator.hub_batteries = [{"id": 0, "percent": 88, "voltage": 11}]
    coordinator.sirens[0] = model.Siren.from_dict({"id": 0, "status": "on"})
    update()
    assert entities == known


def test_diagnostics_wait_for_a_successful_snapshot_even_if_inventory_is_unchanged():
    coordinator = SimpleNamespace(
        last_update_success=False, remotes={0: object()}, repeaters={}, keypads={},
        extensions={}, sirens={}, hub_batteries=[],
    )
    listeners = []
    cleanup = []
    added = []

    def subscribe(callback):
        listeners.append(callback)
        return lambda: listeners.remove(callback)

    coordinator.async_add_listener = subscribe
    entry = SimpleNamespace(entry_id="entry", async_on_unload=cleanup.append)
    entity = SimpleNamespace(unique_id="remote-0")
    build = Mock(return_value=[entity])
    assert modules.sensor.track_diagnostics(coordinator, entry, added.extend, build) == []
    listeners[0]()
    build.assert_not_called()
    coordinator.last_update_success = True
    listeners[0]()
    listeners[0]()
    build.assert_called_once_with(coordinator, "entry")
    assert added == [entity]
    cleanup[0]()
    assert not listeners
