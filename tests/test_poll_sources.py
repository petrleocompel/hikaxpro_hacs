"""Contract checks for the pinned client and read-only comparison summaries."""

import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import patch

import hikaxpro
import pytest
import requests

from custom_components.hikvision_axpro import HikAxProDataUpdateCoordinator
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN
from custom_components.hikvision_axpro.diagnostics import async_get_config_entry_diagnostics
from custom_components.hikvision_axpro.host_diagnostics import ac_power_is_on
from custom_components.hikvision_axpro.poll_comparison import compare_poll_sources
from tools.check_v4_registry import _load


def sources():
    ex = {"RemoteList": [{"Remote": {"id": 0, "charge": "normal", "userNickName": "private-user"}}]}
    batteries = [{"Battery": {"id": 0, "percent": 0, "status": "normal", "voltage": 12}}]
    return {
        "host": {"AlarmHostStatus": {
            "HostStatus": {"ACConnect": False}, "BatteryList": batteries, "ExDevStatus": ex,
        }},
        "peripherals": {"ExDevStatus": deepcopy(ex)},
        "batteries": {"BatteryList": deepcopy(batteries)},
        "ac": {"ACPowerStatus": {"connect": "break"}},
    }


def test_comparison_has_no_values_and_no_fallback_to_itself():
    data = sources()
    assert compare_poll_sources(**data) == dict.fromkeys(
        ["ac_power", "peripherals", "hub_batteries"], "match"
    )
    data["ac"] = None
    data["peripherals"]["ExDevStatus"]["RemoteList"][0]["Remote"]["charge"] = "private-token"
    data["batteries"]["BatteryList"][0]["Battery"]["percent"] = False
    result = compare_poll_sources(**data)
    assert result == {"ac_power": "unavailable", "peripherals": "different", "hub_batteries": "different"}
    assert "private" not in json.dumps(result)
    data["ac"] = {"status": "normal"}
    assert compare_poll_sources(**data)["ac_power"] == "different"
    assert compare_poll_sources(**data, ac_skipped=True)["ac_power"] == "skipped"
    assert compare_poll_sources(
        {"HostStatus": {"ACConnect": True}}, None, None, {"status": "normal"}
    )["ac_power"] == "match"
    assert compare_poll_sources(
        {"ACConnect": False}, None, None, {"status": "normal"}
    )["ac_power"] == "different"
    data["host"] = {}
    assert set(compare_poll_sources(**data).values()) == {"unavailable"}


@pytest.mark.parametrize("bad", [None, "bad", [None], [{}], [{"Battery": {"id": False}}],
                                 [{"Battery": {"id": 0}}] * 2])
def test_bad_lists_are_distinct_from_empty_lists(bad):
    data = sources()
    for block in (data["host"]["AlarmHostStatus"], data["batteries"]):
        block["BatteryList"] = bad
    assert compare_poll_sources(**data)["hub_batteries"] == "unavailable"
    for block in (data["host"]["AlarmHostStatus"], data["batteries"]):
        block["BatteryList"] = []
    for block in (data["host"]["AlarmHostStatus"], data["peripherals"]):
        block["ExDevStatus"]["RemoteList"] = []
    assert compare_poll_sources(**data) == {
        "hub_batteries": "both_empty", "peripherals": "both_empty", "ac_power": "match",
    }
    data["peripherals"]["ExDevStatus"]["OutputList"] = []
    assert compare_poll_sources(**data)["peripherals"] == "unavailable"


def test_real_client_reads_five_or_six_endpoints_and_keeps_direct_values(tmp_path):
    asyncio.run(_exercise(tmp_path))


async def _exercise(folder):
    hass, _, _ = await _load(folder)
    client = hikaxpro.HikAxPro("synthetic.invalid", "synthetic", "synthetic")
    coordinator = HikAxProDataUpdateCoordinator(hass, client, "synthetic", False, None, False, None, 30)
    entry = SimpleNamespace(entry_id="private-id", version=2)
    hass.data[DOMAIN] = {entry.entry_id: {DATA_COORDINATOR: coordinator}}
    data = sources()
    endpoints = {
        "subSystems": {"SubSysList": []},
        "zones": {"ZoneList": [{"Zone": {
            "id": 0, "status": "online", "temperature": False, "armed": "false", "signal": 0,
        }}]},
        "exDevStatus": data["peripherals"],
        "host": data["host"],
        "acPowerStatus": {"status": "normal"},
        "batteries": data["batteries"],
    }
    data["peripherals"]["ExDevStatus"]["RemoteList"][0]["Remote"]["charge"] = "lowPower"
    data["batteries"]["BatteryList"][0]["Battery"]["percent"] = 42
    prefix = "http://synthetic.invalid/ISAPI/SecurityCP/status/"
    expected_six = [f"{prefix}{name}?format=json" for name in endpoints]
    expected_five = [f"{prefix}{name}?format=json" for name in endpoints if name != "acPowerStatus"]
    seen = []

    def send(request, **kwargs):
        assert request.method == "GET" and request.body is None
        seen.append(request.url)
        payload = endpoints[request.url.removeprefix(prefix).removesuffix("?format=json")]
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(payload).encode()
        response._content_consumed = True
        return response

    try:
        # Exercise the actual client, including V3 checked calls and 2.x raw calls.
        with patch.object(requests.Session, "send", side_effect=send):
            await coordinator.async_refresh()
            assert seen == expected_five
            assert coordinator.last_update_success
            assert coordinator.zones[0].armed is None
            assert coordinator.zones[0].temperature is None and coordinator.zones[0].signal == 0
            assert coordinator.remotes[0].charge == "lowPower"
            assert coordinator.hub_batteries[0]["percent"] == 42
            assert coordinator.ac_power_status is None
            assert ac_power_is_on(coordinator.ac_power_status, coordinator.host_status_node) is False
            report = await async_get_config_entry_diagnostics(hass, entry)
            assert seen == expected_five
            assert "private" not in json.dumps(report)
            assert report["refresh"]["logical_reads"] == 5
            assert "ac_power" not in report["refresh"]["read_ms"]
            assert report["ac_sources"] == {"direct": "skipped", "host": "valid"}
            assert report["poll_comparison"] == {
                "ac_power": "skipped", "peripherals": "different", "hub_batteries": "different",
            }
            endpoints["host"] = {}
            seen.clear()
            await coordinator.async_refresh()
            assert seen == expected_six
            assert ac_power_is_on(coordinator.ac_power_status, coordinator.host_status_node) is True
            assert coordinator.ac_sources == {"direct": "valid", "host": "missing"}
            assert set(coordinator.poll_comparison.values()) == {"unavailable"}
            endpoints["acPowerStatus"] = []
            seen.clear()
            await coordinator.async_refresh()
            assert seen == expected_six
            assert ac_power_is_on(coordinator.ac_power_status, coordinator.host_status_node) is None
            assert coordinator.ac_sources == {"direct": "invalid", "host": "missing"}
            assert set(coordinator.poll_comparison.values()) == {"unavailable"}
            endpoints["host"] = deepcopy(data["host"])
            endpoints["host"]["AlarmHostStatus"]["HostStatus"]["ACConnect"] = True
            seen.clear()
            await coordinator.async_refresh()
            assert seen == expected_five
            assert coordinator.ac_power_status is None
            assert ac_power_is_on(coordinator.ac_power_status, coordinator.host_status_node) is True
            assert coordinator.ac_sources == {"direct": "skipped", "host": "valid"}
            assert coordinator.poll_comparison["ac_power"] == "skipped"
    finally:
        await hass.async_stop(force=True)
