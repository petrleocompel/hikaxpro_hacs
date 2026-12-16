"""Contract checks for the pinned client and read-only comparison summaries."""

import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import hikaxpro
import pytest
import requests

from custom_components import hikvision_axpro as integration
from custom_components.hikvision_axpro import HikAxProDataUpdateCoordinator
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN
from custom_components.hikvision_axpro.diagnostics import async_get_config_entry_diagnostics
from custom_components.hikvision_axpro.host_diagnostics import ac_power_is_on
from custom_components.hikvision_axpro.poll_comparison import compare_poll_sources
from custom_components.hikvision_axpro.refresh import StatusRead
from tools.check_v4_registry import _load
from .test_ha_lifecycle import _entry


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
        if isinstance(payload, Exception):
            raise payload
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(payload).encode()
        response._content_consumed = True
        return response

    try:
        # Exercise the actual v3 client wrappers with offline HTTP mocks.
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
            # v3 rejects a JSON list with IncorrectResponseContentError (invalid + response, not transport).
            endpoints["acPowerStatus"] = []
            seen.clear()
            await coordinator.async_refresh()
            assert seen == expected_six
            assert coordinator.ac_power_status is None
            assert ac_power_is_on(coordinator.ac_power_status, coordinator.host_status_node) is None
            assert coordinator.ac_sources == {"direct": "invalid", "host": "missing"}
            assert coordinator.poll_statistics.snapshot()["optional_errors"]["ac_power"] == {
                "response": 1,
            }
            assert set(coordinator.poll_comparison.values()) == {"unavailable"}
            # A malformed JSON object is parsed by v3 and also classified as invalid AC payload.
            endpoints["acPowerStatus"] = {"ACPowerStatus": {"connect": "unexpected"}}
            seen.clear()
            await coordinator.async_refresh()
            assert seen == expected_six
            assert ac_power_is_on(coordinator.ac_power_status, coordinator.host_status_node) is None
            assert coordinator.ac_sources == {"direct": "invalid", "host": "missing"}
            assert set(coordinator.poll_comparison.values()) == {"unavailable"}
            # A transport error is distinct from malformed response (request_failed + transport).
            endpoints["acPowerStatus"] = requests.ConnectionError("private-reset")
            seen.clear()
            await coordinator.async_refresh()
            assert seen == expected_six
            assert coordinator.ac_power_status is None
            assert ac_power_is_on(coordinator.ac_power_status, coordinator.host_status_node) is None
            assert coordinator.ac_sources == {"direct": "request_failed", "host": "missing"}
            assert coordinator.poll_statistics.snapshot()["optional_errors"]["ac_power"] == {
                "response": 1, "transport": 1,
            }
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


def _http_response(status_code: int, body: bytes, headers: dict | None = None) -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    response._content = body
    response._content_consumed = True
    if headers:
        response.headers.update(headers)
    return response


def test_real_client_v3_setup_wrappers_output_status_and_single_login(tmp_path):
    asyncio.run(_exercise_v3_wrappers(tmp_path))


async def _exercise_v3_wrappers(folder):
    hass, _, _ = await _load(folder)
    host = "synthetic-v3.invalid"
    entry = _entry(SimpleNamespace(host=host), 1)
    hass.config_entries._entries[entry.entry_id] = entry
    seen: list[tuple[str, str, bytes | str | None]] = []

    session_cap_xml = (
        b"<SessionLoginCap>"
        b"<sessionID>sess-1</sessionID>"
        b"<challenge>chal-1</challenge>"
        b"<iterations>10</iterations>"
        b"<isIrreversible>false</isIrreversible>"
        b"</SessionLoginCap>"
    )
    interface_xml = (
        f'<NetworkInterfaceList xmlns="{hikaxpro.consts.XML_SCHEMA}">'
        "<NetworkInterface><id>1</id>"
        "<Link><MACAddress>00:11:22:33:77:01</MACAddress></Link>"
        "</NetworkInterface></NetworkInterfaceList>"
    ).encode()
    device_xml = (
        b"<DeviceInfo><deviceName>Synthetic Hub</deviceName>"
        b"<model>DS-PWA96-M2H-WE</model></DeviceInfo>"
    )
    json_bodies = {
        "/ISAPI/SecurityCP/Configuration/zones?format=json": {
            "List": [{
                "Zone": {
                    "id": 0, "zoneName": "Door", "detectorType": "other",
                    "accessModuleType": "localTransmitter", "zoneAttrib": "wired",
                    "stayAwayEnabled": False, "chimeEnabled": False,
                    "silentEnabled": False, "timeout": 0,
                }
            }]
        },
        "/ISAPI/SecurityCP/Configuration/outputs?format=json": {
            "List": [{"Output": {"id": 3, "name": "Relay 3"}}]
        },
        "/ISAPI/SecurityCP/control/capabilities?format=json": {
            "HostControlCap": {"isSptOneKeyAlarmCtrl": True, "isSptSirenCtrl": False}
        },
        "/ISAPI/SecurityCP/status/subSystems?format=json": {"SubSysList": []},
        "/ISAPI/SecurityCP/status/zones?format=json": {"ZoneList": []},
        "/ISAPI/SecurityCP/status/exDevStatus?format=json": {"ExDevStatus": {}},
        "/ISAPI/SecurityCP/status/host?format=json": {
            "AlarmHostStatus": {"HostStatus": {"ACConnect": True, "faultNum": 0}}
        },
        "/ISAPI/SecurityCP/status/batteries?format=json": {"BatteryList": []},
        "/ISAPI/SecurityCP/status/outputStatus?format=json": {
            "OutputSearch": {
                "searchID": "homeassistant",
                "numOfMatches": 1,
                "totalMatches": 1,
                "OutputList": [{"Output": {"id": 3, "name": "Relay 3", "status": "on"}}],
            }
        },
    }

    def send(request, **kwargs):
        path = request.url.removeprefix(f"http://{host}")
        seen.append((request.method, path, request.body))
        if path.startswith("/ISAPI/Security/sessionLogin/capabilities?"):
            return _http_response(200, session_cap_xml)
        if path.startswith("/ISAPI/Security/sessionLogin?"):
            return _http_response(
                200, b"<SessionLogin><statusValue>200</statusValue></SessionLogin>",
                headers={"Set-Cookie": "WebSession=token123; Path=/"},
            )
        if path == "/ISAPI/System/Network/interfaces":
            return _http_response(200, interface_xml)
        if path == "/ISAPI/System/deviceInfo":
            return _http_response(200, device_xml)
        if path in json_bodies:
            return _http_response(200, json.dumps(json_bodies[path]).encode())
        raise AssertionError(f"Unexpected request: {request.method} {path}")

    try:
        with (
            patch.object(requests.Session, "send", side_effect=send),
            patch.object(hass.config_entries, "async_forward_entry_setups", new=AsyncMock(return_value=True)),
        ):
            assert await integration.async_setup_entry(hass, entry)
            coord = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
            assert coord.device_name == "Synthetic Hub"
            assert coord.device_model == "DS-PWA96-M2H-WE"
            assert list(coord.devices) == [0]
            assert list(coord.relays) == [3]
            assert coord.one_key_alarm_supported is True
            assert coord.siren_ctrl_supported is False
            assert sum(1 for _, p, _ in seen if p.startswith("/ISAPI/Security/sessionLogin?")) == 1
            paths = [p for _, p, _ in seen]
            assert paths[2:] == [
                "/ISAPI/System/Network/interfaces",
                "/ISAPI/System/deviceInfo",
                "/ISAPI/SecurityCP/Configuration/zones?format=json",
                "/ISAPI/SecurityCP/Configuration/outputs?format=json",
                "/ISAPI/SecurityCP/control/capabilities?format=json",
                "/ISAPI/SecurityCP/status/subSystems?format=json",
                "/ISAPI/SecurityCP/status/zones?format=json",
                "/ISAPI/SecurityCP/status/exDevStatus?format=json",
                "/ISAPI/SecurityCP/status/host?format=json",
                "/ISAPI/SecurityCP/status/batteries?format=json",
            ]
            # Exercise _update_relays_status -> hikaxpro.output_status() POST wrapper.
            seen.clear()
            relays_search = coord._update_relays_status()
            assert len(seen) == 1
            method, path, body = seen[0]
            assert method == "POST"
            assert path == "/ISAPI/SecurityCP/status/outputStatus?format=json"
            assert json.loads(body) == {
                "OutputCond": {
                    "searchID": "homeassistant",
                    "searchResultPosition": 1,
                    "maxResults": 50,
                    "moduleType": "localWired",
                }
            }
            assert relays_search.output_search is not None
            assert relays_search.output_search.output_list[0].output.id == 3
            assert relays_search.output_search.output_list[0].output.status.value == "on"
    finally:
        await entry._async_process_on_unload(hass)
        await hass.async_stop(force=True)


@pytest.mark.parametrize(
    "auth_error",
    [
        hikaxpro.errors.LockedOut(401, retry_after=60),
        hikaxpro.errors.BadCredentials(401, retries_left=2),
        hikaxpro.errors.SessionExpired(401),
        hikaxpro.errors.AuthenticationError(401),
    ],
    ids=["locked_out", "bad_credentials", "session_expired", "auth_base"],
)
@pytest.mark.parametrize(
    "failing_method",
    [
        "host_control_capabilities",
        "peripherals_status",
        "host_status",
        "ac_power_status",
        "batteries_status",
    ],
)
def test_authentication_errors_always_propagate_from_reads(tmp_path, auth_error, failing_method):
    asyncio.run(_exercise_auth_propagation(tmp_path, auth_error, failing_method))


async def _exercise_auth_propagation(folder, auth_error: Exception, failing_method: str):
    hass, _, _ = await _load(folder)
    panel = SimpleNamespace(
        host="synthetic-auth.invalid",
        host_control_capabilities=lambda: {"HostControlCap": {}},
        subsystem_status=lambda: {"SubSysList": []},
        zone_status=lambda: {"ZoneList": []},
        peripherals_status=lambda: {"ExDevStatus": {}},
        # Omit ACConnect so ac_power_status runs unless host_status itself fails.
        host_status=lambda: {"HostStatus": {"faultNum": 0}},
        ac_power_status=lambda: {"ACPowerStatus": {"connect": "normal"}},
        batteries_status=lambda: {"BatteryList": []},
    )

    def raise_auth():
        raise auth_error

    setattr(panel, failing_method, raise_auth)
    coord = HikAxProDataUpdateCoordinator(hass, panel, "00:11:22:33:88:01", False, None, False, None, 30)
    try:
        with pytest.raises(type(auth_error)):
            if failing_method == "host_control_capabilities":
                coord.load_host_control_capabilities()
            else:
                coord._collect_status(StatusRead())
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize(
    "optional_error",
    [
        hikaxpro.errors.Forbidden(403),
        hikaxpro.errors.Unsupported(404),
    ],
    ids=["forbidden", "unsupported"],
)
def test_permission_and_unsupported_optional_sections_do_not_fail(tmp_path, optional_error):
    asyncio.run(_exercise_optional_permission_unsupported(tmp_path, optional_error))


async def _exercise_optional_permission_unsupported(folder, optional_error: Exception):
    hass, _, _ = await _load(folder)

    def raise_opt():
        raise optional_error

    panel = SimpleNamespace(
        host="synthetic-opt.invalid",
        host_control_capabilities=raise_opt,
        subsystem_status=lambda: {"SubSysList": []},
        zone_status=lambda: {"ZoneList": []},
        peripherals_status=lambda: {"ExDevStatus": {}},
        host_status=raise_opt,
        ac_power_status=raise_opt,
        batteries_status=raise_opt,
    )
    coord = HikAxProDataUpdateCoordinator(hass, panel, "00:11:22:33:88:02", False, None, False, None, 30)
    try:
        coord.load_host_control_capabilities()
        assert coord.host_control_cap is None
        snapshot = coord._collect_status(StatusRead())
        assert snapshot.host_status is None
        assert snapshot.ac_power_status is None
        assert snapshot.hub_batteries == []
        assert snapshot.ac_sources == {"direct": "request_failed", "host": "request_failed"}
        assert snapshot.optional_errors == {
            "host": "http", "ac_power": "http", "hub_batteries": "http",
        }
    finally:
        await hass.async_stop(force=True)
