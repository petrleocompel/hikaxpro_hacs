"""Local wired channels on a synthetic panel B mix.

Hand-written payloads only: a wired zone whose detector type is ``other`` and
whose access module is ``localTransmitter``, with a module channel and no model
or battery, plus a local output that has its own module channel, in the same
response as a wireless zone that does report a battery.

The checks go through the real parsers and the sensor, binary sensor, and
switch setup paths. They lock device identity to the zone id and the output id
across a refresh, including when the wired zone's channel number changes.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from .ha_platforms import load_platforms

loaded = load_platforms()
model, const = loaded.model, loaded.const
sensor_mod, binary_mod, switch_mod = loaded.sensor, loaded.binary, loaded.switch
device_registry_mod = binary_mod.dr

ENTRY_ID = "entry-b"
DEVICE_NAME = "panel-b"
MAC = "001122334455"
LOCAL_ZONE_ID = 4
WIRELESS_ZONE_ID = 7
OUTPUT_ID = 2
OUTPUT_CHANNEL = 1
LOCAL_DEVICE_NO = 11
WIRELESS_DEVICE_NO = 12
OUTPUT_DEVICE_NO = 13

class _Registry:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.devices: dict[tuple[tuple[str, str], ...], dict[str, Any]] = {}

    def async_get_or_create(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        key = tuple(sorted(kwargs["identifiers"]))
        device = self.devices.get(key)
        if device is None:
            device = {"device_id": f"dev-{len(self.devices) + 1}"}
            self.devices[key] = device
        device["last"] = kwargs
        return device


def _zone_status(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "online",
        "tamperEvident": False,
        "shielded": False,
        "bypassed": False,
        "armed": True,
        "isArming": False,
        "alarm": False,
        "subSystemNo": 1,
        "linkageSubSystem": [1],
        "stayAway": False,
        "zoneType": "Instant",
        "sensorStatus": "normal",
    }
    payload.update(overrides)
    return payload


def _zone_config(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "zoneType": "Instant",
        "subSystemNo": 1,
        "linkageSubSystem": [1],
        "stayAwayEnabled": False,
        "chimeEnabled": False,
        "silentEnabled": False,
        "timeout": 0,
    }
    payload.update(overrides)
    return payload


def _local_zone_status(*, alarm: bool, module_channel: int) -> dict[str, Any]:
    return _zone_status(
        id=LOCAL_ZONE_ID,
        name="Wired door",
        alarm=alarm,
        detectorType="other",
        zoneAttrib="wired",
        accessModuleType="localTransmitter",
        moduleChannel=module_channel,
        moduleType="localWired",
        deviceNo=LOCAL_DEVICE_NO,
    )


def _wireless_zone_status(
    *, charge_value: int, signal: int, status: str
) -> dict[str, Any]:
    return _zone_status(
        id=WIRELESS_ZONE_ID,
        name="Hall PIR",
        status=status,
        detectorType="passiveInfraredDetector",
        zoneAttrib="wireless",
        model="0x00001",
        charge="normal",
        chargeValue=charge_value,
        signal=signal,
        deviceNo=WIRELESS_DEVICE_NO,
    )


def _panel_payloads(
    *,
    alarm: bool = True,
    local_channel: int = OUTPUT_CHANNEL,
    charge_value: int = 64,
    signal: int = 80,
    wireless_status: str = "online",
    output_status: str = "on",
) -> dict[str, Any]:
    """Synthetic panel B mix. Values are not taken from a capture."""
    local_status = _local_zone_status(alarm=alarm, module_channel=local_channel)
    wireless_status_payload = _wireless_zone_status(
        charge_value=charge_value, signal=signal, status=wireless_status
    )
    assert "model" not in local_status
    assert "charge" not in local_status
    assert "chargeValue" not in local_status
    return {
        "zones": {
            "ZoneList": [
                {"Zone": local_status},
                {"Zone": wireless_status_payload},
            ]
        },
        "zone_config": {
            "List": [
                {
                    "Zone": _zone_config(
                        id=LOCAL_ZONE_ID,
                        zoneName="Wired door",
                        detectorType="other",
                        zoneAttrib="wired",
                        accessModuleType="localTransmitter",
                        moduleChannel=local_channel,
                        moduleType="localWired",
                        deviceNo=LOCAL_DEVICE_NO,
                    )
                },
                {
                    "Zone": _zone_config(
                        id=WIRELESS_ZONE_ID,
                        zoneName="Hall PIR",
                        detectorType="passiveInfraredDetector",
                        zoneAttrib="wireless",
                        model="0x00001",
                        deviceNo=WIRELESS_DEVICE_NO,
                    )
                },
            ]
        },
        "outputs": {
            "List": [
                {
                    "Output": {
                        "id": OUTPUT_ID,
                        "name": "Local output",
                        "accessModuleType": "localRelay",
                        "moduleChannel": OUTPUT_CHANNEL,
                        "relayAttrib": "wired",
                        "scenarioType": ["manual"],
                        "subSystem": [1],
                        "deviceNo": OUTPUT_DEVICE_NO,
                    }
                }
            ]
        },
        "exdev": {
            "ExDevStatus": {
                "OutputList": [
                    {
                        "Output": {
                            "id": OUTPUT_ID,
                            "name": "Local output",
                            "status": output_status,
                            "accessModuleType": "localTransmitter",
                            "moduleChannel": OUTPUT_CHANNEL,
                            "relayAttrib": "wired",
                            "scenarioType": ["manual"],
                            "subSystemList": [1],
                            "deviceNo": OUTPUT_DEVICE_NO,
                        }
                    }
                ],
                "TransmitterList": [],
                "RepeaterList": [],
                "RemoteList": [],
            }
        },
    }


def _index_like_coordinator(payloads: dict[str, Any]) -> dict[str, Any]:
    """Index parsed objects the way the coordinator stores them for setup."""
    zones_response = model.ZonesResponse.from_dict(payloads["zones"])
    zone_config = model.ZonesConf.from_dict(payloads["zone_config"])
    output_config = model.OutputConfList.from_dict(payloads["outputs"])
    exdev = model.ExDevStatusResponse.from_dict(payloads["exdev"])
    zones = {item.zone.id: item.zone for item in zones_response.zone_list}
    devices = {item.zone.id: item.zone for item in zone_config.list}
    relays = {}
    for item in output_config.list or []:
        if item.output is not None and item.output.id is not None:
            relays[item.output.id] = item.output
    relays_status = {}
    ex = exdev.ex_dev_status
    assert ex is not None and ex.output_list is not None
    for item in ex.output_list:
        if item.output is not None and item.output.id is not None:
            relays_status[item.output.id] = item.output
    return {
        "zone_status": zones_response,
        "zones": zones,
        "devices": devices,
        "relays": relays,
        "relays_status": relays_status,
        "exdev": ex,
    }


def _coordinator(indexed: dict[str, Any]) -> SimpleNamespace:
    async def async_request_refresh() -> None:
        return None

    return SimpleNamespace(
        device_name=DEVICE_NAME,
        mac=MAC,
        device_model="DS-PWA96-M2H-WE",
        last_update_success=True,
        host_status=None,
        host_status_node=None,
        ac_power_status=None,
        hub_batteries=[],
        zone_status=indexed["zone_status"],
        zones=indexed["zones"],
        devices=indexed["devices"],
        relays=indexed["relays"],
        relays_status=indexed["relays_status"],
        sirens={},
        keypads={},
        repeaters={},
        extensions={},
        remotes={},
        siren_ctrl_supported=False,
        siren_control_supported={},
        async_request_refresh=async_request_refresh,
        async_add_listener=Mock(),
    )


def _apply(coordinator: SimpleNamespace, payloads: dict[str, Any]) -> dict[str, Any]:
    indexed = _index_like_coordinator(payloads)
    coordinator.zone_status = indexed["zone_status"]
    coordinator.zones = indexed["zones"]
    coordinator.devices = indexed["devices"]
    coordinator.relays = indexed["relays"]
    coordinator.relays_status = indexed["relays_status"]
    return indexed


def _setup(
    coordinator: SimpleNamespace, registry: _Registry
) -> tuple[list[Any], list[Any], list[Any]]:
    device_registry_mod.async_get = lambda _hass: registry
    sensors: list[Any] = []
    binary: list[Any] = []
    switches: list[Any] = []
    hass = SimpleNamespace(
        data={const.DOMAIN: {ENTRY_ID: {const.DATA_COORDINATOR: coordinator}}}
    )
    entry = SimpleNamespace(entry_id=ENTRY_ID, async_on_unload=Mock())

    async def run() -> None:
        await sensor_mod.async_setup_entry(
            hass, entry, lambda entities, update_before_add=False: sensors.extend(entities)
        )
        await binary_mod.async_setup_entry(
            hass, entry, lambda entities, update_before_add=False: binary.extend(entities)
        )
        await switch_mod.async_setup_entry(
            hass, entry, lambda entities, update_before_add=False: switches.extend(entities)
        )

    asyncio.run(run())
    return sensors, binary, switches


def _ident(*parts: str) -> set[tuple[str, str]]:
    return {(const.DOMAIN, "-".join(parts))}


def _zone_ident(zone_id: int) -> set[tuple[str, str]]:
    return _ident(ENTRY_ID, str(zone_id))


def _relay_ident() -> set[tuple[str, str]]:
    return _ident(ENTRY_ID, "relay", str(OUTPUT_ID))


def _one(entities: list[Any], kind: type, zone_id: int) -> Any:
    matches = [
        entity
        for entity in entities
        if isinstance(entity, kind) and entity.zone.id == zone_id
    ]
    assert len(matches) == 1
    return matches[0]


def _battery_unique_ids(entities: list[Any]) -> set[str]:
    return {
        entity._attr_unique_id
        for entity in entities
        if "battery" in (getattr(entity, "_attr_unique_id", None) or "")
        or getattr(entity, "_attr_unique_id", "").find("-charge-") >= 0
    }


def test_output_channel_is_optional_and_independent_of_identity() -> None:
    for channel in (0, 1, None, False, "unknown"):
        row = {"id": OUTPUT_ID, "status": "off"}
        if channel is not None:
            row["moduleChannel"] = channel
        parsed = model.OutputStatusFull.from_dict(row)
        assert parsed.id == OUTPUT_ID
        if type(channel) is int:
            assert parsed.module_channel == channel
            assert parsed.to_dict() == row
        else:
            assert parsed.module_channel is None
            assert "moduleChannel" not in parsed.to_dict()


def test_local_wired_channel_stays_a_zone_and_a_relay_across_refresh() -> None:
    first = _panel_payloads()
    indexed = _index_like_coordinator(first)
    local = indexed["zones"][LOCAL_ZONE_ID]
    wireless = indexed["zones"][WIRELESS_ZONE_ID]
    local_config = indexed["devices"][LOCAL_ZONE_ID]
    relay = indexed["relays"][OUTPUT_ID]
    output_status = indexed["relays_status"][OUTPUT_ID]
    exdev = indexed["exdev"]

    assert local.detector_type is model.DetectorType.OTHER
    assert local.access_module_type is model.AccessModuleType.LOCAL_TRANSMITTER
    assert local.module_channel == OUTPUT_CHANNEL
    assert local.model is None
    assert local.charge is None
    assert local.charge_value is None
    assert local_config.detector_type is model.DetectorType.OTHER
    assert local_config.access_module_type is model.AccessModuleType.LOCAL_TRANSMITTER
    assert local_config.module_channel == OUTPUT_CHANNEL
    assert local_config.model is None
    assert wireless.detector_type is model.DetectorType.PIR_DETECTOR
    assert wireless.model == "0x00001"
    assert wireless.charge == "normal"
    assert wireless.charge_value == 64
    assert relay.id == OUTPUT_ID
    assert relay.module_channel == OUTPUT_CHANNEL
    assert relay.module_channel != relay.id
    assert relay.access_module_type == "localRelay"
    assert output_status.id == OUTPUT_ID
    assert output_status.access_module_type == "localTransmitter"
    assert output_status.module_channel == OUTPUT_CHANNEL
    assert output_status.charge is None
    assert output_status.charge_value is None
    assert model.relay_status_is_on(output_status.status) is True
    assert exdev.transmitter_list == []
    assert exdev.output_list is not None and len(exdev.output_list) == 1

    coordinator = _coordinator(indexed)
    registry = _Registry()
    sensors, binary, switches = _setup(coordinator, registry)

    assert len(switches) == 1
    relay_entity = switches[0]
    assert isinstance(relay_entity, switch_mod.HikRelaySwitch)
    assert relay_entity._attr_unique_id == f"{DEVICE_NAME}-relay-{OUTPUT_ID}"
    assert relay_entity._attr_device_info["identifiers"] == _relay_ident()
    assert relay_entity._attr_is_on is True

    local_alarm = _one(binary, binary_mod.HikAlarmInfo, LOCAL_ZONE_ID)
    local_status = _one(sensors, sensor_mod.HikStatusInfo, LOCAL_ZONE_ID)
    wireless_battery = _one(sensors, sensor_mod.HikBatteryInfo, WIRELESS_ZONE_ID)
    wireless_charge = _one(sensors, sensor_mod.HikChargeStatus, WIRELESS_ZONE_ID)
    wireless_low = _one(binary, binary_mod.HikBinaryBatteryInfo, WIRELESS_ZONE_ID)
    wireless_motion = _one(binary, binary_mod.HikMotionDetector, WIRELESS_ZONE_ID)
    wireless_battery._handle_coordinator_update()
    wireless_charge._handle_coordinator_update()
    wireless_low._handle_coordinator_update()

    assert local_alarm.device_info["identifiers"] == _zone_ident(LOCAL_ZONE_ID)
    assert local_status.device_info["identifiers"] == _zone_ident(LOCAL_ZONE_ID)
    assert local_alarm.device_info["manufacturer"] == "Unknown"
    assert local_alarm.is_on is True
    assert wireless_battery.device_info["identifiers"] == _zone_ident(WIRELESS_ZONE_ID)
    assert wireless_battery.device_info["manufacturer"] == "HikVision"
    assert wireless_battery._attr_native_value == 64
    assert wireless_charge._attr_native_value == "normal"
    assert wireless_low.is_on is False
    assert wireless_motion.is_on is False
    assert wireless_battery.device_info["identifiers"] != relay_entity._attr_device_info[
        "identifiers"
    ]
    assert not any(
        isinstance(entity, (sensor_mod.HikBatteryInfo, sensor_mod.HikChargeStatus))
        and entity.zone.id == LOCAL_ZONE_ID
        for entity in sensors
    )
    assert not any(
        isinstance(entity, binary_mod.HikBinaryBatteryInfo)
        and entity.zone.id == LOCAL_ZONE_ID
        for entity in binary
    )
    assert not any(
        isinstance(entity, binary_mod.HikMotionDetector) and entity.zone.id == LOCAL_ZONE_ID
        for entity in binary
    )
    assert _battery_unique_ids(sensors + binary) == {
        f"{DEVICE_NAME}-battery-{WIRELESS_ZONE_ID}",
        f"{DEVICE_NAME}-charge-{WIRELESS_ZONE_ID}",
        f"{DEVICE_NAME}-battery-low-{WIRELESS_ZONE_ID}",
    }

    created = {
        key: device["device_id"] for key, device in registry.devices.items()
    }
    assert created.keys() == {
        tuple(sorted(_zone_ident(LOCAL_ZONE_ID))),
        tuple(sorted(_zone_ident(WIRELESS_ZONE_ID))),
        tuple(sorted(_relay_ident())),
    }
    local_registration = next(
        call
        for call in registry.calls
        if call["identifiers"] == _zone_ident(LOCAL_ZONE_ID)
    )
    wireless_registration = next(
        call
        for call in registry.calls
        if call["identifiers"] == _zone_ident(WIRELESS_ZONE_ID)
    )
    relay_registration = next(
        call for call in registry.calls if call["identifiers"] == _relay_ident()
    )
    assert local_registration["model"] == "other"
    assert local_registration["manufacturer"] == "Unknown"
    assert local_registration["name"] == "Wired door"
    assert local_registration["via_device"] == (const.DOMAIN, MAC)
    assert local_registration["model"] != model.AccessModuleType.LOCAL_TRANSMITTER.value
    assert wireless_registration["model"] == "Passive Infrared Detector"
    assert wireless_registration["manufacturer"] == "HikVision"
    assert wireless_registration["via_device"] == (const.DOMAIN, MAC)
    assert relay_registration["name"] == "Local output"
    assert relay_registration["via_device"] == (const.DOMAIN, MAC)
    assert all(
        "transmitter" not in next(iter(call["identifiers"]))[1]
        for call in registry.calls
    )
    assert all("transmitter" not in (call.get("name") or "").lower() for call in registry.calls)

    refreshed = _panel_payloads(
        alarm=False,
        local_channel=OUTPUT_ID,
        charge_value=41,
        signal=70,
        wireless_status="trigger",
        output_status="off",
    )
    refreshed_index = _apply(coordinator, refreshed)
    assert refreshed_index["zones"][LOCAL_ZONE_ID].module_channel == OUTPUT_ID
    assert refreshed_index["zones"][LOCAL_ZONE_ID].model is None
    assert refreshed_index["zones"][LOCAL_ZONE_ID].charge is None
    assert refreshed_index["zones"][LOCAL_ZONE_ID].charge_value is None
    assert refreshed_index["zones"][LOCAL_ZONE_ID] is not local
    assert local.module_channel == OUTPUT_CHANNEL
    assert refreshed_index["exdev"].transmitter_list == []

    local_alarm._handle_coordinator_update()
    wireless_battery._handle_coordinator_update()
    wireless_charge._handle_coordinator_update()
    wireless_motion._handle_coordinator_update()
    relay_entity._handle_coordinator_update()

    assert local_alarm.zone.id == LOCAL_ZONE_ID
    assert local_alarm.device_info["identifiers"] == _zone_ident(LOCAL_ZONE_ID)
    assert local_alarm._attr_unique_id == f"{DEVICE_NAME}-alarm-{LOCAL_ZONE_ID}"
    assert local_alarm.is_on is False
    assert wireless_battery.device_info["identifiers"] == _zone_ident(WIRELESS_ZONE_ID)
    assert wireless_battery._attr_unique_id == f"{DEVICE_NAME}-battery-{WIRELESS_ZONE_ID}"
    assert wireless_battery._attr_native_value == 41
    assert wireless_motion.is_on is True
    assert wireless_motion._attr_unique_id == f"{DEVICE_NAME}-motion-{WIRELESS_ZONE_ID}"
    assert relay_entity._attr_is_on is False
    assert relay_entity._attr_unique_id == f"{DEVICE_NAME}-relay-{OUTPUT_ID}"
    assert relay_entity._attr_device_info["identifiers"] == _relay_ident()

    sensors_again, binary_again, switches_again = _setup(coordinator, registry)
    assert {
        key: device["device_id"] for key, device in registry.devices.items()
    } == created
    assert _one(binary_again, binary_mod.HikAlarmInfo, LOCAL_ZONE_ID).device_info[
        "identifiers"
    ] == _zone_ident(LOCAL_ZONE_ID)
    assert _one(sensors_again, sensor_mod.HikBatteryInfo, WIRELESS_ZONE_ID).zone.id == (
        WIRELESS_ZONE_ID
    )
    assert not any(
        isinstance(entity, (sensor_mod.HikBatteryInfo, sensor_mod.HikChargeStatus))
        and entity.zone.id == LOCAL_ZONE_ID
        for entity in sensors_again
    )
    assert not any(
        isinstance(entity, binary_mod.HikBinaryBatteryInfo)
        and entity.zone.id == LOCAL_ZONE_ID
        for entity in binary_again
    )
    assert len(switches_again) == 1
    assert switches_again[0]._attr_unique_id == f"{DEVICE_NAME}-relay-{OUTPUT_ID}"
    assert switches_again[0]._attr_device_info["identifiers"] == _relay_ident()
    assert switches_again[0]._attr_is_on is False
    assert _battery_unique_ids(sensors_again + binary_again) == _battery_unique_ids(
        sensors + binary
    )
