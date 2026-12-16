"""Run HA against the installed V3 client. Only the HTTP transport is simulated."""
import asyncio
import json
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
import requests
from hikaxpro import errors
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components import hikvision_axpro as component
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN
from tools.check_v4_registry import _load
from .test_ha_lifecycle import Panel, _entry


class Transport:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.fail_at = None
        self.fallback = False
        self.refuse_login = False

    def send(self, request, **kwargs):
        path = urlsplit(request.url).path
        name = path.split("/")[-1]
        if "sessionLogin/capabilities" in path:
            name = "challenge"
        self.calls.append(name)
        assert kwargs["timeout"] == 10
        assert request.method == ("POST" if name == "sessionLogin" else "GET")
        response = requests.Response()
        response.status_code = 200
        response._content_consumed = True
        if name == "challenge":
            assert request.headers["X-Userlevel"] == "1"
            response._content = (
                b"<SessionLoginCap><sessionID>synthetic</sessionID><challenge>private-salt</challenge>"
                b"<iterations>2</iterations><sessionIDVersion>2</sessionIDVersion></SessionLoginCap>"
            )
            return response
        if name == "sessionLogin" and self.refuse_login:
            response.status_code = 401
            response._content = b'{"retryLoginTime":1,"statusValue":401}'
            return response
        if name == "sessionLogin":
            response.headers["Set-Cookie"] = "WebSession=private-cookie; Path=/"
            response._content = b""
            return response
        if name != "subSystems" or not self.refuse_login:
            assert request.headers["Cookie"] == "WebSession=private-cookie"
        if name == self.fail_at:
            if isinstance(self.failure, Exception):
                raise self.failure
            response.status_code, document = self.failure
            response._content = json.dumps(document).encode()
            return response
        if name == "interfaces":
            response._content = (
                b'<NetworkInterfaceList xmlns="http://www.hikvision.com/ver20/XMLSchema">'
                b"<NetworkInterface><id>1</id><Link><MACAddress>00:11:22:33:44:55</MACAddress>"
                b"</Link></NetworkInterface></NetworkInterfaceList>"
            )
        elif name == "deviceInfo":
            response._content = b"<DeviceInfo><deviceName>private-name</deviceName><model>A</model></DeviceInfo>"
        else:
            assert urlsplit(request.url).query == "format=json"
            payload = {
                "zones": {"List": []} if "/Configuration/" in path else {"ZoneList": []},
                "outputs": {},
                "capabilities": {"HostControlCap": {}},
                "subSystems": {"SubSysList": []},
                "exDevStatus": {"ExDevStatus": {}},
                "host": {"HostStatus": {} if self.fallback else {"ACConnect": False}},
                "acPowerStatus": {"ACPowerStatus": {"connect": "normal"}},
                "batteries": {"BatteryList": []},
            }[name]
            response._content = json.dumps(payload).encode()
        return response


FIVE = ["subSystems", "zones", "exDevStatus", "host", "batteries"]
SIX = [*FIVE[:-1], "acPowerStatus", "batteries"]


@pytest.mark.parametrize("section", SIX)
def test_locked_refresh_never_publishes_partial_data_or_retries(tmp_path, caplog, section):
    asyncio.run(_exercise(tmp_path, section))
    assert "private-" not in caplog.text


def test_v3_setup_reads_fallback_and_recovery(tmp_path, caplog):
    asyncio.run(_exercise(tmp_path))
    assert "private-" not in caplog.text


async def _exercise(folder, section=None):
    hass, _, _ = await _load(folder)
    entry = _entry(Panel(1), 1)
    hass.config_entries._entries[entry.entry_id] = entry
    wire = Transport()
    try:
        with (
            patch.object(requests.Session, "send", side_effect=wire.send),
            patch.object(hass.config_entries, "async_forward_entry_setups"),
            patch.object(ConfigEntry, "async_start_reauth", autospec=True) as reauth,
        ):
            assert await component.async_setup_entry(hass, entry)
            coord = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
            assert wire.calls == ["challenge", "sessionLogin", "interfaces", "deviceInfo",
                                  "zones", "outputs", "capabilities", *FIVE]
            wire.calls.clear()
            wire.fallback = True
            if section:
                before = coord.zone_status
                wire.fail_at = section
                wire.failure = (401, {"statusCode": 4, "subStatusCode": "userLocked", "unlockTime": 120})
                await coord.async_refresh()
                assert not coord.last_update_success
                assert isinstance(coord.last_exception, ConfigEntryAuthFailed)
                reauth.assert_called_once_with(entry, hass)
                assert coord.zone_status is before
                assert wire.calls == SIX[:SIX.index(section) + 1]
                assert coord.poll_statistics.snapshot()["failures"] == 1
                wire.calls.clear()
                with pytest.raises(errors.LockedOut):
                    coord.axpro.host_status()
                assert wire.calls == []
                return
            await coord.async_refresh()
            assert coord.last_update_success and wire.calls == SIX
            for name, source in [("host", "host"), ("acPowerStatus", "direct")]:
                wire.calls.clear()
                wire.fail_at = name
                wire.failure = (200, [])
                await coord.async_refresh()
                assert coord.last_update_success and wire.calls == SIX
                assert coord.ac_sources[source] == "invalid"
                assert coord.poll_statistics.snapshot()["optional_errors"][
                    "host" if name == "host" else "ac_power"
                ]["response"] == 1
            for status in (403, 404):
                wire.calls.clear()
                wire.fail_at = "batteries"
                wire.failure = (status, {})
                await coord.async_refresh()
                assert coord.last_update_success and wire.calls == SIX
                assert coord.hub_batteries == []
            wire.fail_at = "zones"
            for failure in (requests.ReadTimeout("private-error"), requests.ConnectionError("private-error")):
                wire.calls.clear()
                wire.failure = failure
                await coord.async_refresh()
                assert not coord.last_update_success
                assert isinstance(coord.last_exception, UpdateFailed)
                assert wire.calls == SIX[:2]
            assert coord.poll_statistics.snapshot()["failed_reads"]["zones"] == {"timeout": 1, "transport": 1}
            wire.calls.clear()
            wire.fail_at = None
            await coord.async_refresh()
            assert coord.last_update_success and wire.calls == SIX
            reauth.assert_not_called()

            # An expired session gets one client-managed renewal per call.
            wire.calls.clear()
            wire.fail_at = "zones"
            wire.failure = (401, {})
            await coord.async_refresh()
            assert not coord.last_update_success
            assert isinstance(coord.last_exception, UpdateFailed)
            assert wire.calls == ["subSystems", "zones", "challenge", "sessionLogin", "zones"]
            reauth.assert_not_called()

            # A refusal during that renewal stops the cycle immediately.
            wire.calls.clear()
            wire.refuse_login = True
            wire.fail_at = "subSystems"
            await coord.async_refresh()
            assert not coord.last_update_success
            assert isinstance(coord.last_exception, ConfigEntryAuthFailed)
            reauth.assert_called_once_with(entry, hass)
            assert wire.calls == ["subSystems", "challenge", "sessionLogin"]
    finally:
        await entry._async_process_on_unload(hass)
        await hass.async_stop(force=True)


@pytest.mark.parametrize(("section", "status", "reason"), [
    ("exDevStatus", 403, "permission"),
    ("exDevStatus", 404, "unsupported"),
    ("deviceInfo", 403, "permission"),
    ("capabilities", 401, "locked"),
])
def test_setup_preserves_typed_read_errors(tmp_path, section, status, reason):
    async def exercise():
        hass, _, _ = await _load(tmp_path)
        entry = _entry(Panel(1), 1)
        hass.config_entries._entries[entry.entry_id] = entry
        wire = Transport()
        wire.fail_at = section
        wire.failure = (status, {"statusCode": 4, "subStatusCode": "ipLocked"} if status == 401 else {})
        expected = ConfigEntryAuthFailed if status == 401 else component.ConfigEntryError
        try:
            with (
                patch.object(requests.Session, "send", side_effect=wire.send),
                patch.object(hass.config_entries, "async_forward_entry_setups") as forward,
                pytest.raises(expected, match=reason) as caught,
            ):
                await component.async_setup_entry(hass, entry)
            assert type(caught.value) is expected
            assert wire.calls[-1] == section and wire.calls.count("sessionLogin") == 1
            assert entry.entry_id not in hass.data.get(DOMAIN, {})
            forward.assert_not_called()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(exercise())


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("status, document, expected", [
    (400, {"statusCode": 4, "subStatusCode": "notSupport"}, False),
    (200, {"ResponseStatus": {"statusCode": 4, "subStatusCode": "notSupport"}}, False),
    (200, {"statusCode": 1, "statusString": "OK"}, True),
    (200, {"statusCode": 4, "subStatusCode": "deviceBusy"}, None),
    (403, {"subStatusCode": "lowPrivilege", "detail": "notSupport"}, errors.Forbidden),
    (503, {"detail": "notSupport"}, errors.DeviceRejected),
])
def test_siren_support_uses_typed_response(tmp_path, caplog, enabled, status, document, expected):
    async def exercise():
        hass, _, _ = await _load(tmp_path)
        try:
            client = component.hikaxpro.HikAxPro("synthetic.invalid", "synthetic", "synthetic")
            coordinator = component.HikAxProDataUpdateCoordinator(
                hass, client, "synthetic", False, None, False, None, 30,
            )
            coordinator.siren_control_supported[1] = True
            response = requests.Response()
            response.status_code = status
            response._content = json.dumps({**document, "errorMsg": "private-message"}).encode()
            response._content_consumed = True
            action = coordinator.siren_on if enabled else coordinator.siren_off
            with patch.object(requests.Session, "send", return_value=response) as send:
                if isinstance(expected, type):
                    with pytest.raises(expected):
                        await action(0)
                else:
                    assert await action(0) is (expected is True)
                send.assert_called_once()
                request = send.call_args.args[0]
                assert request.method == "PUT"
                assert request.url == "http://synthetic.invalid/ISAPI/SecurityCP/control/siren/0?format=json"
                assert json.loads(request.body) == {"SirenCtrl": {"switch": "open" if enabled else "close"}}
            observed = {1: True}
            if isinstance(expected, bool):
                observed[0] = expected
            assert coordinator.siren_control_supported == observed
        finally:
            await hass.async_stop(force=True)

    asyncio.run(exercise())
    assert "private-message" not in caplog.text
