"""Synthetic remote-battery regressions.

Payloads are hand-written. They are not captures from a live panel.
Remotes are read from the ExDevStatus response the coordinator already fetches.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

from .ha_platforms import load_platforms

loaded = load_platforms()

# Distinctive stand-ins. They must never reach logs, attributes, or device info.
SECRET_USER = "user-9f3c2a"
SECRET_NICK = "nick-1b7e4d"
SECRET_SEQ = "serial-88aa21"
SECRET_KEY = "keyfunc-55de90"

DEVICE_NAME = "AX PRO"
ENTRY_A = "entry-a"
ENTRY_B = "entry-b"
MAC_A = "001122334455"
MAC_B = "112233445566"
HOST = "192.0.2.10"
EXDEV_URL = f"http://{HOST}/ISAPI/SecurityCP/status/exDevStatus"


class _Response:
    def __init__(self, status_code: int, payload: Any, text: str = "{}") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return copy.deepcopy(self._payload)


def _remote(remote_id: int, **fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"id": remote_id, "model": "0x81000", "version": "V1.0.0"}
    body.update(fields)
    return {"Remote": body}


def _panel_body(
    remotes: list[dict[str, Any]],
    *,
    output_status: str = "on",
    repeater_charge: str = "normal",
    repeater_percent: int = 80,
    remote_list: Any | None = None,
    output_list: Any | None = None,
) -> dict[str, Any]:
    """Panel B's peripheral mix: remotes, one output, one repeater. Synthetic values."""
    return {
        "ExDevStatus": {
            "OutputList": output_list
            if output_list is not None
            else [
                {
                    "Output": {
                        "id": 5,
                        "name": "Hall output",
                        "status": output_status,
                    }
                }
            ],
            "RepeaterList": [
                {
                    "Repeater": {
                        "id": 1,
                        "name": "Hall repeater",
                        "status": "online",
                        "charge": repeater_charge,
                        "chargeValue": repeater_percent,
                    }
                }
            ],
            "RemoteList": remotes if remote_list is None else remote_list,
        }
    }


def _sample_remotes() -> list[dict[str, Any]]:
    return [
        "not-a-record",
        {
            "Remote": {
                "id": "bad-id",
                "name": "Broken",
                "charge": "lowPower",
                "seq": SECRET_SEQ,
                "relatedNetUserName": SECRET_USER,
                "userNickName": SECRET_NICK,
                "SelKeyList": [{"SelKey": {"key": 1, "func": SECRET_KEY}}],
            }
        },
        {
            "Remote": {
                "id": 99,
                "name": "Almost",
                "charge": "lowPower",
                "seq": SECRET_SEQ,
                "SelKeyList": SECRET_KEY,
            }
        },
        _remote(
            1,
            name="Hall fob",
            seq=SECRET_SEQ,
            charge="normal",
            subSystemList=[],
            SelKeyList=[{"SelKey": {"key": 1, "func": SECRET_KEY}}],
        ),
        _remote(
            2,
            name="Side fob",
            seq=SECRET_SEQ,
            charge="lowPower",
            chargeValue=10,
            status="online",
            relatedNetUserName=SECRET_USER,
            userNickName=SECRET_NICK,
            SelKeyList=[{"SelKey": {"key": 2, "func": SECRET_KEY, "outputNo": 4}}],
        ),
        _remote(3),
        _remote(4, name="Odd fob", charge="not-a-charge"),
        _remote(6, name="Case fob", charge="LowPower"),
    ]


class _AxPro:
    """In-memory panel. Records every status read and never opens a socket."""

    def __init__(self, exdev: dict[str, Any]) -> None:
        self.host = HOST
        self.calls: list[str] = []
        self.exdev: Any = exdev
        self.exdev_status = 200
        self.exdev_text = "{}"
        self.json_error: Exception | None = None

    def peripherals_status(self):
        response = self.make_request(EXDEV_URL, "GET", None, True)
        if response.status_code != 200:
            raise loaded.coordinator.hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, response.text
            )
        return response.json()

    def subsystem_status(self) -> dict[str, Any]:
        self.calls.append("subsystem_status")
        return {"SubSysList": []}

    def zone_status(self) -> dict[str, Any]:
        self.calls.append("zone_status")
        return {"ZoneList": []}

    def host_status(self) -> dict[str, Any]:
        self.calls.append("host_status")
        return {
            "AlarmHostStatus": {
                "HostStatus": {
                    "tamperEvident": False,
                    "ACConnect": True,
                    "faultNum": 0,
                }
            }
        }

    def build_url(self, endpoint: str, is_json: bool = False) -> str:
        return endpoint

    def make_request(self, endpoint: str, method: str, data: Any, is_json: bool) -> _Response:
        self.calls.append(endpoint)
        if endpoint.endswith("/ISAPI/SecurityCP/status/exDevStatus"):
            if self.json_error is not None:
                return _Response(200, self.json_error, self.exdev_text)
            return _Response(self.exdev_status, self.exdev, self.exdev_text)
        if endpoint.endswith("/ISAPI/SecurityCP/status/acPowerStatus"):
            return _Response(404, None)
        if endpoint.endswith("/ISAPI/SecurityCP/status/batteries"):
            return _Response(200, {"BatteryList": []})
        raise AssertionError(f"unexpected request {endpoint}")


_FULL_REFRESH = [
    "subsystem_status",
    "zone_status",
    EXDEV_URL,
    "host_status",
    f"http://{HOST}/ISAPI/SecurityCP/status/acPowerStatus",
    f"http://{HOST}/ISAPI/SecurityCP/status/batteries",
]


class _Registry:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    def async_get_or_create(self, **kwargs: Any) -> dict[str, Any]:
        self.created.append(kwargs)
        return kwargs


def _coordinator(axpro: _AxPro, *, mac: str = MAC_A) -> Any:
    coordinator = loaded.coordinator.HikAxProDataUpdateCoordinator(
        None,
        axpro,
        mac,
        False,
        None,
        False,
        None,
        30,
    )
    coordinator.device_name = DEVICE_NAME
    coordinator.mac = mac
    return coordinator


def _refresh(coordinator: Any, axpro: _AxPro, exdev: dict[str, Any]) -> None:
    axpro.exdev = exdev
    before = len(axpro.calls)
    coordinator._update_data()
    assert axpro.calls[before:] == _FULL_REFRESH
    assert axpro.calls[before:].count(EXDEV_URL) == 1


def _binaries(coordinator: Any, entry_id: str) -> list[Any]:
    return loaded.peripheral.build_peripheral_binary_sensors(coordinator, entry_id)


def _by_unique_id(items: list[Any]) -> dict[str, Any]:
    return {item.unique_id: item for item in items}


def _remote_sensors(coordinator: Any, entry_id: str) -> dict[int, Any]:
    sensors = {}
    for item in _binaries(coordinator, entry_id):
        if item.unique_id.startswith(f"{entry_id}-remote-"):
            remote_id = int(item.unique_id.split("-remote-")[1].split("-")[0])
            sensors[remote_id] = item
    return sensors


def _push(items: list[Any]) -> None:
    for item in items:
        item._handle_coordinator_update()


def _published(entity: Any) -> str:
    extra = getattr(entity, "_attr_extra_state_attributes", None)
    info = entity.device_info
    return " ".join(
        (
            repr(entity.unique_id),
            repr(entity.entity_id),
            repr(entity.name),
            repr(info),
            repr(extra),
        )
    )


def _assert_no_secrets(text: str) -> None:
    for secret in (SECRET_USER, SECRET_NICK, SECRET_SEQ, SECRET_KEY):
        assert secret not in text
    assert "relatedNetUserName" not in text
    assert "userNickName" not in text
    assert "SelKey" not in text


def test_charge_states_and_missing_remote_recover_without_another_poll() -> None:
    axpro = _AxPro(_panel_body(_sample_remotes()))
    coordinator = _coordinator(axpro)
    coordinator._update_data()
    assert axpro.calls == _FULL_REFRESH
    assert sorted(coordinator.remotes) == [1, 2, 3, 4, 6]
    assert 99 not in coordinator.remotes
    assert coordinator.relays_status[5].status == "on"
    assert coordinator.repeaters[1].charge == "normal"

    sensors = _remote_sensors(coordinator, ENTRY_A)
    assert sorted(sensors) == [1, 2, 3, 4, 6]
    assert sensors[1].is_on is False
    assert sensors[1].available is True
    assert sensors[2].is_on is True
    assert sensors[2].available is True
    assert sensors[3].is_on is None
    assert sensors[3].available is False
    assert sensors[4].available is False
    assert sensors[6].available is False
    for remote_id, sensor in sensors.items():
        assert sensor.entity_category == loaded.peripheral.EntityCategory.DIAGNOSTIC
        assert sensor._attr_device_class == loaded.binary.BinarySensorDeviceClass.BATTERY
        assert sensor.unique_id == f"{ENTRY_A}-remote-{remote_id}-battery-low"
        _assert_no_secrets(_published(sensor))

    assert sensors[1].entity_id == "binary_sensor.ax_pro_remote_1_battery_low"
    assert sensors[1].name == "Battery low"
    assert sensors[3].device_info["name"] == "Remote 3"
    assert sensors[1].device_info["name"] == "Hall fob"
    assert sensors[2].device_info["name"] == "Side fob"
    assert "serial_number" not in sensors[2].device_info

    _refresh(
        coordinator,
        axpro,
        _panel_body(
            [record for record in _sample_remotes() if not _is_remote_id(record, 4)],
            output_status="off",
            repeater_charge="lowPower",
            repeater_percent=11,
        ),
    )
    _push(list(sensors.values()))
    assert sensors[1].is_on is False
    assert sensors[1].available is True
    assert 4 not in coordinator.remotes
    assert sensors[4].is_on is None
    assert sensors[4].available is False
    assert coordinator.relays_status[5].status == "off"
    assert coordinator.repeaters[1].charge_value == 11

    _refresh(
        coordinator,
        axpro,
        _panel_body(
            [
                _remote(1, name="Hall fob", charge="lowPower", subSystemList=[]),
                _remote(3, name="  ", charge="normal"),
            ]
        ),
    )
    _push([sensors[1], sensors[3], sensors[4]])
    assert sensors[1].is_on is True
    assert sensors[1].available is True
    assert sensors[3].is_on is False
    assert sensors[3].available is True
    assert sensors[3].device_info["name"] == "Remote 3"
    assert sensors[4].available is False

    _refresh(coordinator, axpro, _panel_body([_remote(3, charge="normal")]))
    _push([sensors[1], sensors[3]])
    assert 1 not in coordinator.remotes
    assert sensors[1].available is False
    assert sensors[1].is_on is None
    assert sensors[3].available is True

    _refresh(coordinator, axpro, _panel_body([_remote(1, name="Hall fob", charge="lowPower")]))
    _push([sensors[1]])
    assert sensors[1].available is True
    assert sensors[1].is_on is True
    assert sensors[1].unique_id == f"{ENTRY_A}-remote-1-battery-low"
    coordinator.state = "triggered"
    assert sensors[1].is_on is True
    coordinator.last_update_success = False
    assert sensors[1].available is False
    coordinator.last_update_success = True
    assert sensors[1].available is True


def _is_remote_id(record: Any, remote_id: int) -> bool:
    if not isinstance(record, dict):
        return False
    remote = record.get("Remote")
    return isinstance(remote, dict) and remote.get("id") == remote_id


def test_malformed_remote_does_not_drop_other_records_or_types() -> None:
    parsed = loaded.coordinator.ExDevStatusResponse.from_dict(_panel_body(_sample_remotes()))
    assert parsed.ex_dev_status is not None
    remotes = [
        item.remote
        for item in parsed.ex_dev_status.remote_list or []
        if item.remote is not None and item.remote.id is not None
    ]
    assert [remote.id for remote in remotes] == [1, 2, 3, 4, 6]
    assert parsed.ex_dev_status.output_list[0].output.id == 5
    assert parsed.ex_dev_status.repeater_list[0].repeater.id == 1
    hall = next(remote for remote in remotes if remote.id == 1)
    assert hall.sub_system_list == []
    assert hall.related_net_user_name is None
    assert hall.sel_key_list[0].sel_key.output_no is None

    broken_section = _panel_body(
        [],
        remote_list={"Remote": {"id": 1, "relatedNetUserName": SECRET_USER, "seq": SECRET_SEQ}},
    )
    isolated = loaded.coordinator.ExDevStatusResponse.from_dict(broken_section)
    assert isolated.ex_dev_status is not None
    assert isolated.ex_dev_status.remote_list == []
    assert isolated.ex_dev_status.output_list[0].output.status == "on"
    assert isolated.ex_dev_status.repeater_list[0].repeater.name == "Hall repeater"

    failed = loaded.coordinator.ExDevStatusResponse.from_dict(
        {
            "ExDevStatus": {
                "OutputList": "nope",
                "RemoteList": [
                    _remote(1, relatedNetUserName=SECRET_USER, seq=SECRET_SEQ, charge="normal")
                ],
            }
        }
    )
    assert failed.ex_dev_status is None


def test_same_name_panels_keep_separate_devices_and_existing_ids(caplog) -> None:
    body = _panel_body(_sample_remotes())
    panel_a = _AxPro(body)
    panel_b = _AxPro(copy.deepcopy(body))
    coord_a = _coordinator(panel_a, mac=MAC_A)
    coord_b = _coordinator(panel_b, mac=MAC_B)
    with caplog.at_level(logging.DEBUG):
        coord_a._update_data()
        coord_b._update_data()
    _assert_no_secrets(caplog.text)
    assert "Skipped 3 malformed remote record(s)" in caplog.text

    registry = _Registry()
    loaded.peripheral.register_peripheral_devices(registry, coord_a, ENTRY_A)
    loaded.peripheral.register_peripheral_devices(registry, coord_b, ENTRY_B)
    idents = {next(iter(item["identifiers"]))[1]: item for item in registry.created}
    remote_a = idents[f"{ENTRY_A}-remote-1"]
    remote_b = idents[f"{ENTRY_B}-remote-1"]
    repeater_a = idents[f"{ENTRY_A}-repeater-1"]
    assert remote_a["config_entry_id"] == ENTRY_A
    assert remote_b["config_entry_id"] == ENTRY_B
    assert remote_a["via_device"] == (loaded.const.DOMAIN, MAC_A)
    assert remote_b["via_device"] == (loaded.const.DOMAIN, MAC_B)
    assert remote_a["name"] == "Hall fob"
    assert repeater_a["name"] == "Hall repeater"
    assert remote_a["identifiers"] != repeater_a["identifiers"]
    for item in registry.created:
        assert "serial_number" not in item
        _assert_no_secrets(repr(item))

    sensors_a = _remote_sensors(coord_a, ENTRY_A)
    sensors_b = _remote_sensors(coord_b, ENTRY_B)
    assert sensors_a[1].unique_id == f"{ENTRY_A}-remote-1-battery-low"
    assert sensors_b[1].unique_id == f"{ENTRY_B}-remote-1-battery-low"
    assert sensors_a[1].unique_id != sensors_b[1].unique_id
    assert sensors_a[1].device_info["via_device"] == (loaded.const.DOMAIN, MAC_A)
    assert sensors_b[1].device_info["via_device"] == (loaded.const.DOMAIN, MAC_B)

    binaries = _by_unique_id(_binaries(coord_a, ENTRY_A))
    repeater_low = binaries[f"{ENTRY_A}-repeater-1-battery-low"]
    assert repeater_low.unique_id == f"{ENTRY_A}-repeater-1-battery-low"
    assert repeater_low.unique_id.startswith(f"{ENTRY_A}-")
    sensors = loaded.peripheral.build_peripheral_sensors(coord_a, ENTRY_A)
    repeater_battery = next(
        item for item in sensors if item.unique_id == f"{ENTRY_A}-repeater-1-battery"
    )
    _push([repeater_low, repeater_battery])
    assert repeater_low.is_on is False
    assert repeater_battery.native_value == 80
    panel_a.exdev = _panel_body(
        _sample_remotes(), repeater_charge="lowPower", repeater_percent=11, output_status="off"
    )
    panel_a.calls.clear()
    coord_a._update_data()
    assert panel_a.calls == _FULL_REFRESH
    _push([repeater_low, repeater_battery])
    assert repeater_low.is_on is True
    assert repeater_battery.native_value == 11
    assert coord_a.relays_status[5].status == "off"

    relay = loaded.switch.HikRelaySwitch(
        coord_a,
        loaded.coordinator.RelaySwitchConf(id=5, name="Hall output"),
        ENTRY_A,
    )
    assert relay.unique_id == f"{ENTRY_A}-relay-5"
    relay._handle_coordinator_update()
    assert relay.is_on is False
    assert all("-remote-" not in (item.unique_id or "") for item in sensors)
    remote_binaries = [item for item in binaries.values() if "-remote-" in item.unique_id]
    assert remote_binaries
    assert all(item.unique_id.endswith("-battery-low") for item in remote_binaries)

    coord_a.device_name = "Renamed panel"
    rebuilt = _remote_sensors(coord_a, ENTRY_A)
    assert rebuilt[1].unique_id == sensors_a[1].unique_id


def test_setup_uses_the_existing_exdev_read(caplog) -> None:
    axpro = _AxPro(_panel_body(_sample_remotes()))
    coordinator = _coordinator(axpro)

    async def _refresh_once() -> None:
        coordinator._update_data()

    coordinator._update_data()  # The entry initializes before platform setup.
    coordinator.async_request_refresh = _refresh_once
    registry = _Registry()
    added: list[Any] = []

    def _add(entities: list[Any], update_before_add: bool = False) -> None:
        added.extend(entities)

    hass = SimpleNamespace(
        data={
            loaded.const.DOMAIN: {
                ENTRY_A: {loaded.const.DATA_COORDINATOR: coordinator}
            }
        }
    )
    entry = SimpleNamespace(entry_id=ENTRY_A, async_on_unload=Mock())
    coordinator.async_add_listener = Mock()
    with patch.object(loaded.binary.dr, "async_get", return_value=registry), caplog.at_level(logging.DEBUG):
        asyncio.run(loaded.binary.async_setup_entry(hass, entry, _add))
    assert axpro.calls == _FULL_REFRESH
    assert not any("remote" in call.lower() for call in axpro.calls)
    _assert_no_secrets(caplog.text)

    remotes = {
        item.unique_id: item
        for item in added
        if isinstance(item.unique_id, str) and item.unique_id.startswith(f"{ENTRY_A}-remote-")
    }
    assert set(remotes) == {
        f"{ENTRY_A}-remote-{remote_id}-battery-low" for remote_id in (1, 2, 3, 4, 6)
    }
    assert remotes[f"{ENTRY_A}-remote-2-battery-low"].is_on is True
    registered = {next(iter(item["identifiers"]))[1] for item in registry.created}
    assert f"{ENTRY_A}-remote-1" in registered
    assert f"{ENTRY_A}-repeater-1" in registered
    for item in registry.created:
        _assert_no_secrets(repr(item))


def test_errors_do_not_include_the_peripheral_body(caplog) -> None:
    secret_body = _panel_body(
        [_remote(1, name="Hall fob", charge="normal", relatedNetUserName=SECRET_USER, seq=SECRET_SEQ)]
    )
    axpro = _AxPro(secret_body)
    axpro.exdev_status = 500
    axpro.exdev_text = f"{SECRET_USER} {SECRET_SEQ} {SECRET_KEY}"
    coordinator = _coordinator(axpro)
    with caplog.at_level(logging.DEBUG):
        try:
            coordinator._update_data()
        except ValueError as err:
            assert err.__suppress_context__
            message = str(err)
        else:
            raise AssertionError("expected the exDevStatus failure")
    _assert_no_secrets(message)
    _assert_no_secrets(caplog.text)
    assert "exDevStatus request failed" in message

    caplog.clear()
    axpro.exdev_status = 200
    axpro.json_error = ValueError(f"decoder saw {SECRET_USER} {SECRET_NICK}")
    with caplog.at_level(logging.DEBUG):
        try:
            coordinator._update_data()
        except ValueError as err:
            assert err.__suppress_context__
            message = str(err)
        else:
            raise AssertionError("expected the JSON failure")
    _assert_no_secrets(message)
    _assert_no_secrets(caplog.text)

    caplog.clear()
    axpro.json_error = None
    axpro.exdev = {
        "ExDevStatus": {
            SECRET_USER: [],
            "OutputList": "nope",
            "RemoteList": [
                {
                    "Remote": {
                        "id": 1,
                        "relatedNetUserName": SECRET_USER,
                        "userNickName": SECRET_NICK,
                        "seq": SECRET_SEQ,
                        "SelKeyList": [{"SelKey": {"func": SECRET_KEY}}],
                    }
                }
            ],
        }
    }
    with caplog.at_level(logging.DEBUG):
        coordinator._update_data()
    assert coordinator.remotes == {}
    assert coordinator.relays_status == {}
    _assert_no_secrets(caplog.text)
    assert "Invalid external device status" in caplog.text
    assert "RemoteList:1" in caplog.text


def test_remote_discovered_after_empty_setup_and_malformed_record() -> None:
    axpro = _AxPro(_panel_body([]))
    coordinator = _coordinator(axpro)
    listeners = []
    unload = []

    async def refresh():
        coordinator._update_data()
        for listener in list(listeners):
            listener()

    def subscribe(listener):
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    coordinator._update_data()
    coordinator.async_request_refresh = refresh
    coordinator.async_add_listener = subscribe
    entry = SimpleNamespace(entry_id=ENTRY_A, async_on_unload=unload.append)
    hass = SimpleNamespace(
        data={loaded.const.DOMAIN: {ENTRY_A: {loaded.const.DATA_COORDINATOR: coordinator}}}
    )
    added = []
    with patch.object(loaded.binary.dr, "async_get", return_value=_Registry()):
        asyncio.run(loaded.binary.async_setup_entry(
            hass, entry, lambda items, *_: added.extend(items)
        ))
        assert axpro.calls == _FULL_REFRESH
        added.clear()
        coordinator.last_update_success = False
        axpro.exdev = _panel_body([_remote(0, charge="lowPower")])
        asyncio.run(refresh())
        assert not added
        coordinator.last_update_success = True
        for records, count in [
            ([_remote(0, charge="lowPower", SelKeyList=SECRET_KEY)], 0),
            ([_remote(0, charge="lowPower")], 1),
            ([], 1),
            ([_remote(0, charge="normal")], 1),
            ([_remote(0, charge="normal"), _remote(2)], 2),
        ]:
            axpro.calls.clear()
            axpro.exdev = _panel_body(records)
            asyncio.run(refresh())
            assert axpro.calls == _FULL_REFRESH
            assert len(added) == count
            if count:
                assert added[0].unique_id == f"{ENTRY_A}-remote-0-battery-low"
                assert added[0].device_info["via_device"] == (loaded.const.DOMAIN, MAC_A)
                assert added[0].available == bool(records)
                if records:
                    assert added[0].is_on == (records[0]["Remote"]["charge"] == "lowPower")
        assert added[1].unique_id == f"{ENTRY_A}-remote-2-battery-low"
        assert not added[1].available
        for unsubscribe in unload:
            unsubscribe()
        assert not listeners
        axpro.exdev = _panel_body([_remote(3, charge="normal")])
        asyncio.run(refresh())
        assert len(added) == 2
