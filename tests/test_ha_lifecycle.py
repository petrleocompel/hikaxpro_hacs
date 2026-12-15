"""Real HA coordinator and registry lifecycle with an in-memory client."""
import asyncio
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntry, SOURCE_USER
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components import hikvision_axpro as integration
from custom_components.hikvision_axpro import (
    alarm_control_panel, binary_sensor, button, config_flow, diagnostics, sensor, switch,
)
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN
from tools.check_v4_registry import _load


class Panel:
    """Only implement reads. Every operation must be accounted for."""

    def __init__(self, number):
        self.host = f"private-{number}.invalid"
        self.mac = f"00:11:22:33:44:0{number}"
        self.areas = []
        self.zones = []
        self.peripherals = {}
        self.batteries = []
        self.calls = []
        self.fail = False

    def get_interface_mac_address(self, number):
        assert number == 1
        self.calls.append("interface")
        return self.mac

    def build_url(self, url, as_json):
        return url

    def make_request(self, endpoint, method, data, as_json):
        assert method == "GET" and data is None
        name = endpoint.rsplit("/", 1)[-1]
        self.calls.append(name)
        if name == "exDevStatus" and self.fail:
            raise ConnectionError("private-error")
        content = {
            "deviceInfo": {},
            "zones": {"List": []},
            "outputs": {},
            "capabilities": {"HostControlCap": {}},
            "exDevStatus": {"ExDevStatus": self.peripherals},
            "acPowerStatus": {"ACPowerStatus": {"connect": "normal"}},
            "batteries": {"BatteryList": self.batteries},
        }[name]
        return SimpleNamespace(
            status_code=200, json=lambda: content,
            text="<DeviceInfo><deviceName>private-name</deviceName><model>private-model</model></DeviceInfo>",
        )

    def peripherals_status(self):
        return self.make_request("exDevStatus", "GET", None, True).json()

    def subsystem_status(self):
        self.calls.append("areas")
        return {"SubSysList": self.areas}

    def zone_status(self):
        self.calls.append("zone_status")
        return {"ZoneList": self.zones, "private-field": "private-value"}

    def host_status(self):
        self.calls.append("host")
        return {"HostStatus": {"faultNum": 0, "private-field": "private-user"}}


def _entry(panel, number):
    data = config_flow.CONFIGURE_SCHEMA({
        integration.CONF_HOST: panel.host,
        integration.CONF_USERNAME: "private-user",
        integration.CONF_PASSWORD: "private-password",
        integration.CONF_CODE: "private-code",
        integration.ALLOW_SUBSYSTEMS: True,
        integration.ENABLE_DEBUG_OUTPUT: number == 1,
    })
    return ConfigEntry(
        version=2, minor_version=1, domain=DOMAIN, title="private-title",
        data=data, options={}, source=SOURCE_USER, unique_id=None,
        discovery_keys={}, subentries_data=[],
    )


def test_reload_recovery_and_diagnostics(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger=integration.__name__):
        asyncio.run(_exercise(tmp_path, caplog))


async def _exercise(folder, caplog):
    hass, _, _ = await _load(folder)
    first, other = Panel(1), Panel(2)
    entries = [_entry(first, 1), _entry(other, 2)]
    entities = {}
    measurements = {}
    clients = {panel.host: panel for panel in [first, other]}
    for entry in entries:
        hass.config_entries._entries[entry.entry_id] = entry

    async def forward(entry, platforms):
        # Run every actual platform against an in-memory add callback.
        before = clients[entry.data[integration.CONF_HOST]].calls.copy()
        measurements[entry.entry_id] = []
        for module in (sensor, binary_sensor, switch, button):
            await module.async_setup_entry(
                hass, entry, lambda batch, *_args: measurements[entry.entry_id].extend(batch)
            )
        assert clients[entry.data[integration.CONF_HOST]].calls == before
        entities[entry.entry_id] = []
        await alarm_control_panel.async_setup_entry(
            hass, entry, lambda batch, *_args: entities[entry.entry_id].extend(batch)
        )

    async def unload(entry):
        assert await integration.async_unload_entry(hass, entry)
        await entry._async_process_on_unload(hass)

    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", side_effect=lambda host, *a, **k: clients[host]),
            patch.object(hass.config_entries, "async_forward_entry_setups", side_effect=forward),
            patch.object(hass.config_entries, "async_unload_platforms", new=AsyncMock(return_value=True)),
        ):
            for entry in entries:
                assert await integration.async_setup_entry(hass, entry)
            entry, second = entries
            key = entry.entry_id
            coordinator = hass.data[DOMAIN][key][DATA_COORDINATOR]
            peer = hass.data[DOMAIN][second.entry_id][DATA_COORDINATOR]
            assert coordinator.config_entry is entry and peer.config_entry is second
            assert caplog.text.count("AX Pro refresh counts") == 1
            assert "private-" not in caplog.text
            assert len(entities[key]) == 1 and not entities[key][0].available
            initial_calls = other.calls.copy()
            assert first.calls == initial_calls == [
                "interface", "deviceInfo", "zones", "outputs", "capabilities",
                "areas", "zone_status", "exDevStatus", "host", "acPowerStatus", "batteries",
            ]
            first.calls.clear()
            first.areas = [{"SubSys": {"id": 1, "alarm": False, "arming": "arming", "name": "private-area"}}]
            await coordinator.async_refresh()
            assert first.calls == ["areas", "zone_status", "exDevStatus", "host", "acPowerStatus", "batteries"]
            main, area = entities[key]
            assert main.available and area.available
            assert main.alarm_state == area.alarm_state == "arming"
            first.areas = []
            await coordinator.async_refresh()
            assert not area.available and not main.available
            assert area.alarm_state is None
            first.areas = [{"SubSys": {"id": 1, "alarm": False, "arming": "away"}}]
            first.fail = True
            await coordinator.async_refresh()
            assert not coordinator.last_update_success and not area.available
            assert coordinator.state is None and not coordinator.sub_systems
            read = diagnostics.async_get_config_entry_diagnostics
            failed = await read(hass, entry)
            assert set(failed) == {
                "schema_version", "coordinator_present", "last_update_success", "poll_statistics",
            }
            assert failed["schema_version"] == 2 and failed["coordinator_present"] is True
            assert failed["last_update_success"] is False
            assert failed["poll_statistics"]["successes"] == 3
            assert failed["poll_statistics"]["failures"] == 1
            assert "private-" not in json.dumps(failed)
            assert first.mac not in json.dumps(failed) and key not in json.dumps(failed)
            first.fail = False
            await coordinator.async_refresh()
            assert entities[key] == [main, area] and area.available
            assert area.alarm_state == main.alarm_state == "armed_away"
            before = first.calls.copy()
            report = await read(hass, entry)
            assert report["counts"]["areas"] == 1
            assert (await read(hass, second))["counts"]["areas"] == 0
            assert first.calls == before and other.calls == initial_calls
            assert "private-" not in json.dumps(report) + caplog.text
            assert first.mac not in json.dumps(report)
            assert key not in json.dumps(report)
            assert report["poll_comparison"] == dict.fromkeys(
                ("ac_power", "peripherals", "hub_batteries"), "unavailable"
            )

            # Zone zero first appears after setup, then begins reporting new fields.
            baseline = len(measurements[key])
            first.zones = [{"Zone": {"id": 0, "name": "private-zone", "status": "online"}}]
            await coordinator.async_refresh()
            assert len(measurements[key]) == baseline + 1
            first.zones[0]["Zone"].update(armed=False, temperature=0, chargeValue=0)
            await coordinator.async_refresh()
            by_uid = {item.unique_id: item for item in measurements[key]}
            assert len(by_uid) == len(measurements[key]) == baseline + 4
            assert len(measurements[second.entry_id]) == baseline
            assert by_uid[f"{key}-armed-0"].is_on is True
            assert by_uid[f"{key}-temp-0"].native_value == 0
            assert by_uid[f"{key}-battery-0"].native_value == 0
            first.zones = []
            await coordinator.async_refresh()
            assert not by_uid[f"{key}-armed-0"].available
            assert not by_uid[f"{key}-battery-0"].available
            first.zones = [{"Zone": {"id": 0, "status": "online", "armed": True, "chargeValue": 21}}]
            await coordinator.async_refresh()
            assert len(measurements[key]) == len(by_uid)
            assert by_uid[f"{key}-armed-0"].is_on is False
            assert by_uid[f"{key}-battery-0"].native_value == 21
            assert by_uid[f"{key}-battery-0"].available
            assert not by_uid[f"{key}-temp-0"].available
            assert other.calls == initial_calls

            await unload(entry)
            assert not coordinator._listeners
            assert await read(hass, entry) == {"schema_version": 2, "coordinator_present": False}
            first.fail = True
            with pytest.raises(ConfigEntryNotReady):
                await integration.async_setup_entry(hass, entry)
            await entry._async_process_on_unload(hass)
            assert key not in hass.data[DOMAIN]
            first.fail = False
            with patch.object(first, "zone_status", return_value={"private-field": "private-value"}):
                with pytest.raises(ConfigEntryNotReady, match="Invalid AX Pro setup response") as error:
                    await integration.async_setup_entry(hass, entry)
            await entry._async_process_on_unload(hass)
            assert error.value.__suppress_context__
            assert key not in hass.data[DOMAIN]
            assert other.calls == initial_calls
            assert await integration.async_setup_entry(hass, entry)
            assert hass.data[DOMAIN][key][DATA_COORDINATOR] is not coordinator
            assert [item.unique_id for item in entities[key]] == [main.unique_id, area.unique_id]
            assert hass.data[DOMAIN][second.entry_id][DATA_COORDINATOR] is peer
            assert other.calls == initial_calls
            await unload(entry)
            await unload(second)
    finally:
        await hass.async_stop(force=True)


def test_real_ha_state_transitions(tmp_path):
    """Use HA's entity platforms, registry and state machine for late zone fields."""
    asyncio.run(_exercise_states(tmp_path))


async def _exercise_states(folder):
    from datetime import timedelta
    from homeassistant.helpers.entity_platform import EntityPlatform

    hass, devices, registry = await _load(folder)
    platforms = []
    panels = [Panel(1), Panel(2)]
    entries = [_entry(panel, i) for i, panel in enumerate(panels, 1)]
    clients = {panel.host: panel for panel in panels}

    async def forward(entry, _platforms):
        for domain, module in (("sensor", sensor), ("binary_sensor", binary_sensor)):
            platform = EntityPlatform(
                hass=hass, logger=logging.getLogger(__name__), domain=domain,
                platform_name=DOMAIN, platform=module, scan_interval=timedelta(seconds=30),
                entity_namespace=None,
            )
            platforms.append(platform)
            assert await platform.async_setup_entry(entry)

    async def refresh(index, **fields):
        panel = panels[index]
        panel.zones = [{"Zone": {"id": 0, "name": "Hall", **fields}}] if fields else []
        coordinator = hass.data[DOMAIN][entries[index].entry_id][DATA_COORDINATOR]
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    def row(index, domain, suffix):
        key = f"{entries[index].entry_id}-{suffix}"
        entity_id = registry.async_get_entity_id(domain, DOMAIN, key)
        assert entity_id is not None
        return registry.async_get(entity_id)

    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", side_effect=lambda host, *a, **k: clients[host]),
            patch.object(hass.config_entries, "async_forward_entry_setups", side_effect=forward),
        ):
            for entry in entries:
                hass.config_entries._entries[entry.entry_id] = entry
                assert await integration.async_setup_entry(hass, entry)
            panels[0].peripherals = {"RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}]}
            await refresh(0, armed=False, chargeValue=0)
            await refresh(1, armed=True, chargeValue=34)
            armed = row(0, "binary_sensor", "armed-0")
            battery = row(0, "sensor", "battery-0")
            peer = row(1, "binary_sensor", "armed-0")
            remote = row(0, "binary_sensor", "remote-0-battery-low")
            assert remote.device_id != armed.device_id
            assert hass.states.get(remote.entity_id).state == "off"
            assert armed.device_id == battery.device_id != peer.device_id
            assert devices.async_get(armed.device_id).config_entries == {entries[0].entry_id}
            assert hass.states.get(armed.entity_id).state == "on"
            assert hass.states.get(battery.entity_id).state == "0"
            assert hass.states.get(peer.entity_id).state == "off"
            panels[0].fail = True
            await refresh(0, armed=True, chargeValue=22)
            assert hass.states.get(remote.entity_id).state == "unavailable"
            assert hass.states.get(armed.entity_id).state == "unavailable"
            assert hass.states.get(peer.entity_id).state == "off"
            panels[0].fail = False
            panels[0].peripherals = {}
            await refresh(0)
            assert hass.states.get(remote.entity_id).state == "unavailable"
            assert hass.states.get(armed.entity_id).state == "unavailable"
            assert hass.states.get(battery.entity_id).state == "unavailable"
            assert hass.states.get(peer.entity_id).state == "off"
            panels[0].peripherals = {"RemoteList": [{"Remote": {"id": 0, "charge": "lowPower"}}]}
            await refresh(0, armed=True, chargeValue=22)
            assert hass.states.get(remote.entity_id).state == "on"
            assert row(0, "binary_sensor", "armed-0").entity_id == armed.entity_id
            assert hass.states.get(armed.entity_id).state == "off"
            assert hass.states.get(battery.entity_id).state == "22"
            await _check_peripheral_states(hass, panels[0], row, refresh)
            await _check_communications(hass, panels, row, refresh)
            coordinator = hass.data[DOMAIN][entries[0].entry_id][DATA_COORDINATOR]
            duration = sensor.HikRefreshDuration(coordinator, entries[0].entry_id)
            assert duration.native_unit_of_measurement == "ms"
            assert duration.available and duration.native_value == coordinator.duration_ms
            assert duration.native_value >= 0
    finally:
        for platform in platforms:
            await platform.async_reset()
        for entry in entries:
            await entry._async_process_on_unload(hass)
        await hass.async_stop(force=True)

async def _check_peripheral_states(hass, panel, row, refresh):
    """Check first publication, ambiguous data and recovery in real HA states."""
    panel.batteries = [{"Battery": {"id": 0, "percent": 0}}, {"Battery": {"id": 1, "percent": 60}}]
    panel.peripherals = {
        "KeypadList": [{"Keypad": {"id": 0, "status": "online"}}],
        "SirenList": [{"Siren": {"id": 0, "status": "off"}}],
        "RepeaterList": [{"Repeater": {"id": 0, "chargeValue": 0}}],
    }
    await refresh(0)
    hub = row(0, "sensor", "hub-battery-0")
    other = row(0, "sensor", "hub-battery-1")
    keypad = row(0, "binary_sensor", "keypad-0-online")
    siren = row(0, "binary_sensor", "siren-0-sounding")
    repeater = row(0, "sensor", "repeater-0-battery")

    def state(entity):
        return hass.states.get(entity.entity_id).state

    assert state(hub) == state(repeater) == "0"
    assert state(other) == "60"
    assert state(keypad) == "on"
    assert state(siren) == "off"

    panel.batteries.append({"Battery": {"id": 0, "percent": 99}})
    panel.peripherals = {"KeypadList": [{"Keypad": {"id": 0, "status": "unrecognized"}}]}
    await refresh(0)
    assert state(hub) == state(keypad) == state(siren) == state(repeater) == "unavailable"
    assert state(other) == "60"

    panel.batteries = [{"Battery": {"id": 0, "percent": 75, "voltage": 12}}]
    panel.peripherals = {
        "KeypadList": [{"Keypad": {"id": 0, "status": "offline", "tamperEvident": False}}],
        "SirenList": [{"Siren": {"id": 0, "status": "on"}}],
        "RepeaterList": [{"Repeater": {"id": 0, "chargeValue": 20}}],
    }
    await refresh(0)
    assert state(hub) == "75"
    assert state(other) == "unavailable"
    assert state(keypad) == "off"
    assert state(siren) == "on"
    assert state(repeater) == "20"
    assert state(row(0, "sensor", "hub-battery-voltage-0")) == "12"
    assert state(row(0, "binary_sensor", "keypad-0-tamper")) == "off"


async def _check_communications(hass, panels, row, refresh):
    """Late reporting, loss and recovery on two independent HA panel devices."""
    links = {
        "wired": "normal", "wifi": "break", "mobile": "break", "cloud": "normal",
        "mobileSignal": "4", "wifiSignal": 0, "wifiName": "private-network",
        "SIMNum": "private-sim",
    }

    def host():
        panels[0].calls.append("host")
        return {"AlarmHostStatus": {"HostStatus": {"ACConnect": False}, "CommuniStatus": links}}

    def state(entity):
        return hass.states.get(entity.entity_id).state

    duration = row(0, "sensor", "refresh-duration")
    assert duration.disabled_by == "integration"
    failures = row(0, "sensor", "refresh-failures")
    initial = int(state(failures))
    with (
        patch.object(panels[0], "host_status", side_effect=host),
        patch.object(panels[1], "host_status", return_value={"CommuniStatus": {"wired": "break"}}),
    ):
        before = len(panels[0].calls)
        await refresh(0)
        assert len(panels[0].calls) - before == 5
        await refresh(1)
        wired, wifi, mobile, cloud, conflict = [
            row(0, "binary_sensor", f"communication-{key}")
            for key in ("wired", "wifi", "mobile", "cloud", "ip-conflict")
        ]
        peer = row(1, "binary_sensor", "communication-wired")
        assert wired.device_id == failures.device_id != peer.device_id
        assert state(wired) == state(cloud) == "on"
        assert state(peer) == state(wifi) == state(mobile) == state(conflict) == "off"
        assert hass.states.get(wired.entity_id).attributes["device_class"] == "connectivity"
        assert hass.states.get(conflict.entity_id).attributes["device_class"] == "problem"
        level = row(0, "sensor", "communication-wifi-signal")
        cellular = row(0, "sensor", "communication-mobile-signal")
        assert state(level) == "0" and state(cellular) == "4"
        for entity in (level, cellular, wired, wifi, mobile, cloud, conflict):
            assert entity.entity_category == "diagnostic"
            attributes = str(hass.states.get(entity.entity_id).attributes)
            assert "private-network" not in attributes and "private-sim" not in attributes
        links.clear()
        links.update(wired="ipConflict", mobileSignal=True, wifiSignal=5, cloud="unknown")
        await refresh(0)
        assert state(conflict) == "on"
        for entity in (level, cellular, wired, wifi, mobile, cloud):
            assert state(entity) == "unavailable"
        links.clear()
        await refresh(0)
        assert state(conflict) == "unavailable"
        links.update(wired="normal", mobileSignal=0, wifiSignal=4)
        await refresh(0)
        assert state(conflict) == "off" and state(wired) == "on"
        assert state(level) == "4" and state(cellular) == "0"
        panels[0].fail = True
        for delta in (1, 2):
            await refresh(0)
            assert state(failures) == str(initial + delta)
            assert state(wired) == "unavailable" and state(peer) == "off"
        panels[0].fail = False
        await refresh(0)
        assert state(wired) == "on" and state(failures) == str(initial + 2)
        assert row(0, "binary_sensor", "communication-wired").entity_id == wired.entity_id
