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
from custom_components.hikvision_axpro import alarm_control_panel, config_flow, diagnostics
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN
from tools.check_v4_registry import _load


class Panel:
    """Only implement reads. Every operation must be accounted for."""

    def __init__(self, number):
        self.host = f"private-{number}.invalid"
        self.mac = f"00:11:22:33:44:0{number}"
        self.areas = []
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
            "exDevStatus": {"ExDevStatus": {}},
            "acPowerStatus": {"ACPowerStatus": {"connect": "normal"}},
            "batteries": {"BatteryList": []},
        }[name]
        return SimpleNamespace(
            status_code=200, json=lambda: content,
            text="<DeviceInfo><deviceName>private-name</deviceName><model>private-model</model></DeviceInfo>",
        )

    def subsystem_status(self):
        self.calls.append("areas")
        return {"SubSysList": self.areas}

    def zone_status(self):
        self.calls.append("zone_status")
        return {"ZoneList": [], "private-field": "private-value"}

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
    clients = {panel.host: panel for panel in [first, other]}
    for entry in entries:
        hass.config_entries._entries[entry.entry_id] = entry

    async def forward(entry, platforms):
        # Use the actual alarm platform with an in-memory add callback.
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
            assert await read(hass, entry) == {
                "schema_version": 2, "coordinator_present": True, "last_update_success": False,
            }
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
