"""Logs for zone, area, and platform setup stay free of private panel data.

Synthetic values only. No panel, network, captures, or credentials.
"""

from __future__ import annotations

import asyncio
import io
import logging
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from typing import Any

from .ha_platforms import load_platforms

loaded = load_platforms()
model = loaded.model

NAME = "canarynamepriv8k"
PANEL = "canarypanelpriv8k"
LOC = "canarylocpriv8k"
IDENT = "canaryidpriv8k"
VALUE = "canaryvaluepriv8k"
ERR = "canaryerrpriv8k"
CANARIES = (NAME, PANEL, LOC, IDENT, VALUE, ERR)
ENTRY_ID = "entry-privacy"


def _assert_canaries_absent(caplog: Any, echoed: str) -> None:
    parts = [caplog.text, echoed]
    for record in caplog.records:
        parts.append(record.getMessage())
        if record.args:
            parts.append(repr(record.args))
        if record.exc_text:
            parts.append(record.exc_text)
        if record.exc_info and record.exc_info[1] is not None:
            parts.append(str(record.exc_info[1]))
    blob = "\n".join(parts)
    for canary in CANARIES:
        assert canary not in blob


def _messages(caplog: Any) -> list[str]:
    return [record.getMessage() for record in caplog.records]


def _zone(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": 1,
        "name": NAME,
        "armed": True,
        "status": "online",
        "tamperEvident": False,
        "shielded": False,
        "bypassed": False,
        "alarm": False,
        "subSystemNo": 1,
        "linkageSubSystem": [1],
        "detectorType": "passiveInfraredDetector",
        "stayAway": False,
        "zoneType": "Instant",
        "zoneAttrib": "wireless",
        "temperature": 21,
        "charge": "normal",
        "chargeValue": 80,
        "signal": 70,
        "model": "0x00001",
        "version": IDENT,
        "mountingType": LOC,
    }
    payload.update(overrides)
    return payload


def _zone_config(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": 1,
        "zoneName": NAME,
        "detectorType": "passiveInfraredDetector",
        "zoneType": "Instant",
        "zoneAttrib": "wireless",
        "subSystemNo": 1,
        "linkageSubSystem": [1],
        "stayAwayEnabled": False,
        "chimeEnabled": False,
        "silentEnabled": False,
        "timeout": 0,
        "detectorSeq": IDENT,
    }
    payload.update(overrides)
    return payload


def _registry() -> SimpleNamespace:
    created: list[dict[str, Any]] = []

    def async_get_or_create(**kwargs: Any) -> dict[str, Any]:
        created.append(kwargs)
        return {"device_id": f"dev-{len(created)}"}

    registry = SimpleNamespace(created=created, async_get_or_create=async_get_or_create)
    loaded.sensor.dr.async_get = lambda _hass: registry
    return registry


def _coordinator(**overrides: Any) -> SimpleNamespace:
    async def async_request_refresh() -> None:
        return None

    base = dict(
        device_name=PANEL,
        mac=IDENT,
        device_model="DS-PWA96-M2H-WE",
        last_update_success=True,
        host_status=None,
        host_status_node=None,
        ac_power_status=None,
        hub_batteries=[],
        zone_status=None,
        zones={},
        devices={},
        relays={},
        relays_status={},
        sirens={},
        keypads={},
        repeaters={},
        extensions={},
        remotes={},
        siren_ctrl_supported=False,
        siren_control_supported={},
        one_key_alarm_supported=True,
        async_request_refresh=async_request_refresh,
        async_add_listener=lambda _listener: None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_malformed_zone_and_area_logs_field_labels_only(caplog: Any) -> None:
    zone_payload = _zone(
        status=VALUE,
        detectorType=VALUE,
        zoneType=VALUE,
        zoneAttrib=VALUE,
        accessModuleType=VALUE,
        linkageSubSystem=VALUE,
        MagnetShockCurrentStatus=VALUE,
    )
    config_payload = _zone_config(
        detectorType=VALUE,
        zoneType=VALUE,
        zoneAttrib=None,
        timeoutType=VALUE,
        newKeyZoneTriggerTypeCfg=VALUE,
        zoneStatusCfg=VALUE,
        CrossZoneCfg=VALUE,
        RelatedPIRCAM={"linkagePIRCAMName": LOC, "supportLinkageZones": VALUE},
        detectorWiringMode=VALUE,
        detectorAccessMode=VALUE,
        AMMode=VALUE,
        accessModuleType=VALUE,
        AlarmSoundInterlink=VALUE,
        RelatedChanList=[
            {
                "RelatedChan": {
                    "cameraSeq": IDENT,
                    "relatedChan": 1,
                    "linkageCameraName": LOC,
                    "relator": VALUE,
                }
            }
        ],
    )
    area_payload = {
        "id": 2,
        "name": NAME,
        "arming": VALUE,
        "alarm": False,
        "enabled": True,
        "delayTime": 15,
    }
    echoed = io.StringIO()
    with redirect_stdout(echoed), redirect_stderr(echoed), caplog.at_level(logging.DEBUG):
        zone = model.Zone.from_dict(zone_payload)
        config = model.ZoneConfig.from_dict(config_payload)
        area = model.SubSys.from_dict(area_payload)

    assert zone.name == NAME
    assert zone.mounting_type == LOC
    assert zone.version == IDENT
    assert zone.armed is True
    assert zone.status is None
    assert zone.detector_type is None
    assert zone.zone_type is None
    assert zone.zone_attrib is None
    assert zone.access_module_type is None
    assert zone.linkage_sub_system is None
    assert zone.magnet_shock_current_status is None

    assert config.zone_name == NAME
    assert config.detector_seq == IDENT
    assert config.detector_type is model.DetectorType.OTHER
    assert config.zone_type is None
    assert config.timeout_type is None
    assert config.cross_zone_cfg is None
    assert config.related_pircam is None
    assert config.access_module_type is None
    assert config.alarm_sound_interlink is None
    channel = config.related_chan_list[0].related_chan
    assert channel.camera_seq == IDENT
    assert channel.linkage_camera_name == LOC
    assert channel.relator is None

    assert area.name == NAME
    assert area.alarm is False
    assert area.enabled is True
    assert area.delay_time == 15
    assert area.arming is None

    messages = _messages(caplog)
    for context, field in (
        ("zone", "linkageSubSystem"),
        ("zone", "status"),
        ("zone", "detectorType"),
        ("zone", "zoneType"),
        ("zone", "zoneAttrib"),
        ("zone", "accessModuleType"),
        ("zone", "MagnetShockCurrentStatus"),
        ("zone config", "detectorType"),
        ("zone config", "zoneType"),
        ("zone config", "timeoutType"),
        ("zone config", "newKeyZoneTriggerTypeCfg"),
        ("zone config", "zoneStatusCfg"),
        ("zone config", "CrossZoneCfg"),
        ("zone config", "RelatedPIRCAM"),
        ("zone config", "detectorWiringMode"),
        ("zone config", "detectorAccessMode"),
        ("zone config", "AMMode"),
        ("zone config", "accessModuleType"),
        ("zone config", "AlarmSoundInterlink"),
        ("related channel", "relator"),
        ("area", "arming"),
    ):
        assert f"Invalid {context} field {field}" in messages
    _assert_canaries_absent(caplog, echoed.getvalue())


def test_valid_zone_area_and_sensor_setup_keep_private_text_out_of_logs(caplog: Any) -> None:
    zones = model.ZonesResponse.from_dict(
        {
            "ZoneList": [
                {"Zone": _zone()},
                {"Zone": _zone(id=2, detectorType="magneticContact", temperature=None, charge=None, chargeValue=None, signal=None)},
            ]
        }
    )
    config = model.ZoneConfig.from_dict(_zone_config())
    area = model.SubSys.from_dict(
        {
            "id": 1,
            "name": NAME,
            "arming": "away",
            "alarm": False,
            "enabled": True,
            "delayTime": 30,
        }
    )
    relay = model.RelaySwitchConf.from_dict({"id": 9, "name": NAME})
    assert area.arming is model.Arming.AWAY
    assert area.name == NAME
    assert config.zone_name == NAME
    assert config.detector_type is model.DetectorType.PIR_DETECTOR
    assert zones.zone_list[0].zone.mounting_type == LOC
    assert zones.zone_list[0].zone.version == IDENT

    indexed = {item.zone.id: item.zone for item in zones.zone_list}
    coordinator = _coordinator(
        zone_status=zones,
        zones=indexed,
        devices={1: config},
        relays={9: relay},
        relays_status={9: SimpleNamespace(status="on")},
    )
    registry = _registry()
    sensors: list[Any] = []
    binary: list[Any] = []
    switches: list[Any] = []
    buttons: list[Any] = []
    hass = SimpleNamespace(
        data={
            loaded.const.DOMAIN: {
                ENTRY_ID: {loaded.const.DATA_COORDINATOR: coordinator}
            }
        }
    )
    entry = SimpleNamespace(entry_id=ENTRY_ID, async_on_unload=lambda _unsub: None)
    echoed = io.StringIO()

    async def _setup() -> None:
        await loaded.sensor.async_setup_entry(
            hass, entry, lambda entities, update_before_add=False: sensors.extend(entities)
        )
        await loaded.binary.async_setup_entry(
            hass, entry, lambda entities, update_before_add=False: binary.extend(entities)
        )
        await loaded.switch.async_setup_entry(
            hass, entry, lambda entities, update_before_add=False: switches.extend(entities)
        )
        await loaded.button.async_setup_entry(
            hass, entry, lambda entities, update_before_add=False: buttons.extend(entities)
        )

    with redirect_stdout(echoed), redirect_stderr(echoed), caplog.at_level(logging.DEBUG):
        asyncio.run(_setup())

    assert any(isinstance(entity, loaded.sensor.HikTemperature) for entity in sensors)
    assert any(entity.entity_id.startswith(f"sensor.{PANEL}_") for entity in sensors)
    assert len(switches) == 1
    assert switches[0].entity_id.startswith(f"switch.{PANEL}_")
    assert switches[0]._attr_is_on is True
    assert len(buttons) == 2
    assert any(call.get("name") == NAME for call in registry.created)
    messages = _messages(caplog)
    assert "Adding zone device with config" in messages
    assert "Adding zone device without config" in messages
    assert f"Setting up {len(sensors)} sensors" in messages
    assert f"Setting up {len(binary)} binary sensors" in messages
    assert "Adding relay switch" in messages
    assert f"Setting up {len(switches)} switches" in messages
    assert f"Setting up {len(buttons)} buttons" in messages
    assert not any(message.startswith("Invalid ") for message in messages)
    _assert_canaries_absent(caplog, echoed.getvalue())


def test_relay_switch_errors_omit_identifiers_and_exception_text(caplog: Any) -> None:
    switch = model.RelaySwitchConf.from_dict({"id": 4, "name": NAME})

    async def _boom(_switch_id: int) -> bool:
        raise RuntimeError(f"response text {ERR} for {NAME} at {LOC} id {IDENT}")

    async def _reject(_switch_id: int) -> bool:
        return False

    failing = _coordinator(relay_on=_boom, relay_off=_boom)
    rejected = _coordinator(relay_on=_reject, relay_off=_reject)
    status = SimpleNamespace(status="on")
    failing.relays_status = {4: status}
    rejected.relays_status = {4: status}
    boom_on = loaded.switch.HikRelaySwitch(failing, switch, ENTRY_ID)
    boom_off = loaded.switch.HikRelaySwitch(failing, switch, ENTRY_ID)
    reject_on = loaded.switch.HikRelaySwitch(rejected, switch, ENTRY_ID)
    reject_off = loaded.switch.HikRelaySwitch(rejected, switch, ENTRY_ID)
    ok = loaded.switch.HikRelaySwitch(
        _coordinator(
            relay_on=lambda _switch_id: _async_true(),
            relay_off=lambda _switch_id: _async_true(),
            relays_status={4: SimpleNamespace(status="off")},
        ),
        switch,
        ENTRY_ID,
    )
    assert PANEL in boom_on.entity_id
    assert boom_on._attr_is_on is True
    echoed = io.StringIO()

    async def _run() -> None:
        await boom_on.async_turn_on()
        await boom_off.async_turn_off()
        await reject_on.async_turn_on()
        await reject_off.async_turn_off()
        await ok.async_turn_on()

    with redirect_stdout(echoed), redirect_stderr(echoed), caplog.at_level(logging.DEBUG):
        asyncio.run(_run())

    assert boom_on._available is False
    assert boom_on._attr_is_on is True
    assert boom_off._available is False
    assert boom_off._attr_is_on is True
    assert reject_on._available is False
    assert reject_on._attr_is_on is True
    assert reject_off._available is False
    assert reject_off._attr_is_on is True
    assert ok._available is True
    assert ok._attr_is_on is True
    messages = _messages(caplog)
    assert messages.count("Relay switch turn on failed (RuntimeError)") == 1
    assert messages.count("Relay switch turn off failed (RuntimeError)") == 1
    assert messages.count("Relay switch turn on failed") == 1
    assert messages.count("Relay switch turn off failed") == 1
    assert all(record.exc_info is None for record in caplog.records)
    _assert_canaries_absent(caplog, echoed.getvalue())


async def _async_true() -> bool:
    return True
