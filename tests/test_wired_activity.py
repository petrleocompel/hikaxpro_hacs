"""Local wired zone generic Activity binary sensor tests.

Hand-written synthetic payloads only. No network, live panels, or commands.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntry, SOURCE_USER
from homeassistant.helpers.entity_platform import EntityPlatform

from custom_components import hikvision_axpro as integration
from custom_components.hikvision_axpro import (
    alarm_control_panel as real_alarm_control_panel,
    binary_sensor as real_binary_sensor,
    config_flow,
    sensor as real_sensor,
)
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN as REAL_DOMAIN
from tools.check_v4_registry import _load

from .ha_platforms import load_platforms

loaded = load_platforms()
model = loaded.model
const = loaded.const
binary = loaded.binary
sensor = loaded.sensor
switch = loaded.switch
DOMAIN = const.DOMAIN
AccessModuleType = model.AccessModuleType
DetectorType = model.DetectorType
Status = model.Status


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


def _zone_dict(zone_id: int = 0, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": zone_id,
        "name": f"Wired zone {zone_id}",
        "status": "online",
        "detectorType": "other",
        "accessModuleType": "localTransmitter",
        "zoneAttrib": "wired",
        "moduleChannel": 1,
        "moduleType": "localWired",
        "armed": True,
        "alarm": False,
        "bypassed": False,
        "tamperEvident": False,
    }
    payload.update(overrides)
    return payload


def _config_dict(zone_id: int = 0, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": zone_id,
        "zoneName": f"Wired zone {zone_id}",
        "detectorType": "other",
        "accessModuleType": "localTransmitter",
        "zoneAttrib": "wired",
        "moduleChannel": 1,
        "moduleType": "localWired",
        "stayAwayEnabled": False,
        "chimeEnabled": False,
        "silentEnabled": False,
        "timeout": 0,
    }
    payload.update(overrides)
    return payload


def _make_harness(
    *,
    zones: dict[int, Any] | None = None,
    devices: dict[int, Any] | None = None,
    relays: dict[int, Any] | None = None,
    relays_status: dict[int, Any] | None = None,
    entry_id: str = "entry-a",
    device_name: str = "Panel M2H",
    mac: str = "001122334455",
    last_update_success: bool = True,
) -> dict[str, Any]:
    listeners: list[Any] = []
    cleanup: list[Any] = []
    entities: dict[str, Any] = {}
    registry = _Registry()

    def subscribe(listener):
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    def add(items, *_args):
        for item in items:
            assert item.unique_id not in entities, f"duplicate registration: {item.unique_id}"
            entities[item.unique_id] = item

    coordinator = SimpleNamespace(
        last_update_success=last_update_success,
        zones={} if zones is None else zones,
        devices={} if devices is None else devices,
        relays={} if relays is None else relays,
        relays_status={} if relays_status is None else relays_status,
        remotes={},
        repeaters={},
        keypads={},
        extensions={},
        sirens={},
        hub_batteries=[],
        host_status_node=None,
        ac_power_status=None,
        siren_ctrl_supported=False,
        siren_control_supported={},
        device_name=device_name,
        mac=mac,
        device_model="DS-PWA96-M2H-WE",
        async_request_refresh=AsyncMock(),
        async_add_listener=subscribe,
    )
    entry = SimpleNamespace(entry_id=entry_id, async_on_unload=cleanup.append)
    hass = SimpleNamespace(
        data={DOMAIN: {entry_id: {const.DATA_COORDINATOR: coordinator}}}
    )
    with patch.object(binary.dr, "async_get", return_value=registry):
        for platform in (sensor, binary, switch):
            asyncio.run(platform.async_setup_entry(hass, entry, add))

    def update() -> None:
        with patch.object(binary.dr, "async_get", return_value=registry):
            for listener in list(listeners):
                listener()

    def unload() -> None:
        for unsubscribe in list(cleanup):
            unsubscribe()
        assert not listeners
        coordinator.async_request_refresh.assert_not_called()

    return {
        "coordinator": coordinator,
        "entities": entities,
        "registry": registry,
        "update": update,
        "unload": unload,
    }


def _activities(entities: dict[str, Any]) -> list[Any]:
    return [
        entity for entity in entities.values() if isinstance(entity, binary.HikZoneActivity)
    ]


def test_confirmed_wired_activity_metadata_identity_and_no_motion_assumption() -> None:
    """Zone 0 uses zone identity, generic Activity metadata, and no motion class."""
    zone = model.Zone.from_dict(_zone_dict(0, moduleChannel=3, status="online"))
    config = model.ZoneConfig.from_dict(_config_dict(0, moduleChannel=3))
    harness = _make_harness(zones={0: zone}, devices={0: config})
    try:
        activities = _activities(harness["entities"])
        assert len(activities) == 1
        entity = activities[0]

        assert entity.unique_id == "entry-a-activity-0"
        assert entity.entity_id == "binary_sensor.panel_m2h_activity_0"
        assert entity.name == "Activity"
        assert entity._attr_has_entity_name is True
        assert entity._attr_device_class is None
        assert getattr(entity, "device_class", None) is None
        assert getattr(entity, "_attr_entity_category", None) is None
        assert getattr(entity, "_attr_icon", None) is None
        assert entity.device_info["identifiers"] == {(DOMAIN, "entry-a-0")}
        assert entity.device_info["manufacturer"] == "Unknown"
        assert entity.is_on is False
        assert entity.available is True
        assert (
            binary.HikZoneActivity._handle_coordinator_update
            is binary.CoordinatorEntity._handle_coordinator_update
        )
        assert not any(
            isinstance(item, binary.HikMotionDetector)
            for item in harness["entities"].values()
        )
        # Reuses the single zone device shared with sensor/binary_sensor entities.
        assert list(harness["registry"].devices) == [((DOMAIN, "entry-a-0"),)]
    finally:
        harness["unload"]()


@pytest.mark.parametrize("detector", [None, "future-detector", "omitted"])
def test_config_fallback_is_not_confirmation(detector):
    data = _config_dict()
    if detector == "omitted":
        del data["detectorType"]
    else:
        data["detectorType"] = detector
    config = model.ZoneConfig.from_dict(data)
    assert config.detector_type is DetectorType.OTHER
    zone = model.Zone.from_dict(_zone_dict(detectorType=None, status="trigger"))
    harness = _make_harness(zones={0: zone}, devices={0: config})
    try:
        assert not _activities(harness["entities"])
        harness["coordinator"].devices[0] = model.ZoneConfig.from_dict(_config_dict())
        harness["update"]()
        activity, = _activities(harness["entities"])
        assert activity.is_on is True
        harness["coordinator"].devices[0] = config
        harness["update"]()
        assert not activity.available and activity.is_on is None
    finally:
        harness["unload"]()


@pytest.mark.parametrize("source, field", [
    ("zone", "detectorType"), ("zone", "accessModuleType"), ("zone", "zoneAttrib"),
    ("config", "detectorType"), ("config", "accessModuleType"),
])
def test_unrecognized_mapping_cannot_be_masked_by_the_other_source(source, field):
    zone, config = _zone_dict(), _config_dict()
    (zone if source == "zone" else config)[field] = "future-value"
    harness = _make_harness(
        zones={0: model.Zone.from_dict(zone)}, devices={0: model.ZoneConfig.from_dict(config)}
    )
    try:
        assert not _activities(harness["entities"])
    finally:
        harness["unload"]()


@pytest.mark.parametrize(
    ("zone_overrides", "config_overrides"),
    [
        ({}, {}),
        ({"zoneAttrib": None}, {"zoneAttrib": None}),
        ({}, None),
        ({"detectorType": None, "accessModuleType": None, "zoneAttrib": None}, {}),
        ({"detectorType": None}, {"accessModuleType": None}),
        ({"accessModuleType": None}, {"detectorType": None}),
    ],
    ids=[
        "both-zone-and-config",
        "both-without-zone-attrib",
        "zone-only",
        "config-only",
        "split-module-on-zone-detector-on-config",
        "split-detector-on-zone-module-on-config",
    ],
)
def test_confirmation_from_parsed_zone_and_or_config(
    zone_overrides: dict[str, Any],
    config_overrides: dict[str, Any] | None,
) -> None:
    """Confirm localTransmitter + other from parsed zone, config, or split across both."""
    zdata = _zone_dict(4, status="trigger")
    for key, value in zone_overrides.items():
        if value is None:
            zdata.pop(key, None)
        else:
            zdata[key] = value
    zone = model.Zone.from_dict(zdata)

    devices: dict[int, Any] = {}
    if config_overrides is not None:
        cdata = _config_dict(4)
        for key, value in config_overrides.items():
            if value is None:
                cdata.pop(key, None)
            else:
                cdata[key] = value
        devices[4] = model.ZoneConfig.from_dict(cdata)

    harness = _make_harness(zones={4: zone}, devices=devices)
    try:
        activities = _activities(harness["entities"])
        assert len(activities) == 1
        assert activities[0].unique_id == "entry-a-activity-4"
        assert activities[0].is_on is True
        assert activities[0].available is True
    finally:
        harness["unload"]()


@pytest.mark.parametrize(
    "other_module",
    [m for m in AccessModuleType if m is not AccessModuleType.LOCAL_TRANSMITTER],
    ids=[m.value for m in AccessModuleType if m is not AccessModuleType.LOCAL_TRANSMITTER],
)
def test_non_local_transmitter_access_modules_excluded(other_module: AccessModuleType) -> None:
    """Every access module type other than localTransmitter is excluded."""
    zone = model.Zone.from_dict(
        _zone_dict(2, accessModuleType=other_module.value, detectorType="other")
    )
    config = model.ZoneConfig.from_dict(
        _config_dict(2, accessModuleType=other_module.value, detectorType="other")
    )
    harness = _make_harness(zones={2: zone}, devices={2: config})
    try:
        assert _activities(harness["entities"]) == []
    finally:
        harness["unload"]()


def test_authoritative_config_conflicts_wireless_and_outputs_excluded() -> None:
    """Respect authoritative config, reject conflicts, wireless detectors, and outputs."""
    zones = {
        # 1: config says PIR while zone says other -> authoritative config wins (motion only)
        1: model.Zone.from_dict(_zone_dict(1, detectorType="other")),
        # 2: config says other while zone says PIR -> conflict, excluded
        2: model.Zone.from_dict(_zone_dict(2, detectorType="passiveInfraredDetector")),
        # 3: config says eightWiredZone while zone says localTransmitter -> conflict, excluded
        3: model.Zone.from_dict(_zone_dict(3, accessModuleType="localTransmitter")),
        # 4: zone says eightWiredZone while config says localTransmitter -> conflict, excluded
        4: model.Zone.from_dict(_zone_dict(4, accessModuleType="eightWiredZone")),
        # 5: wireless zoneAttrib on zone -> excluded
        5: model.Zone.from_dict(_zone_dict(5, zoneAttrib="wireless")),
        # 6: wireless zoneAttrib on config -> excluded
        6: model.Zone.from_dict(_zone_dict(6, zoneAttrib="wired")),
        # 7: normal wireless PIR detector -> excluded
        7: model.Zone.from_dict({
            "id": 7, "name": "Hall PIR", "status": "online",
            "detectorType": "passiveInfraredDetector", "zoneAttrib": "wireless",
            "model": "0x00001",
        }),
        # 8: wireless magnetic contact -> excluded
        8: model.Zone.from_dict({
            "id": 8, "name": "Door", "status": "online",
            "detectorType": "wirelessExternalMagnetDetector", "zoneAttrib": "wireless",
            "magnetOpenStatus": False,
        }),
        # 9: detectorType=other without accessModuleType -> excluded
        9: model.Zone.from_dict({
            "id": 9, "name": "Unknown other", "status": "online", "detectorType": "other",
        }),
        # 10: accessModuleType=localTransmitter without detectorType -> excluded
        10: model.Zone.from_dict({
            "id": 10, "name": "No detector", "status": "online",
            "accessModuleType": "localTransmitter",
        }),
    }
    devices = {
        1: model.ZoneConfig.from_dict(_config_dict(1, detectorType="passiveInfraredDetector")),
        2: model.ZoneConfig.from_dict(_config_dict(2, detectorType="other")),
        3: model.ZoneConfig.from_dict(_config_dict(3, accessModuleType="eightWiredZone")),
        4: model.ZoneConfig.from_dict(_config_dict(4, accessModuleType="localTransmitter")),
        6: model.ZoneConfig.from_dict(_config_dict(6, zoneAttrib="wireless")),
    }
    # Outputs with accessModuleType=localTransmitter must never become Activity sensors.
    relays = {
        20: model.RelaySwitchConf.from_dict({
            "id": 20, "name": "Local output", "accessModuleType": "localRelay",
            "moduleChannel": 1, "relayAttrib": "wired",
        })
    }
    relays_status = {
        20: model.OutputStatusFull.from_dict({
            "id": 20, "name": "Local output", "status": "on",
            "accessModuleType": "localTransmitter", "moduleChannel": 1,
        })
    }

    harness = _make_harness(
        zones=zones, devices=devices, relays=relays, relays_status=relays_status
    )
    try:
        assert _activities(harness["entities"]) == []
        # Authoritative PIR config on zone 1 still produces the motion detector.
        assert "entry-a-motion-1" in harness["entities"]
        assert isinstance(harness["entities"]["entry-a-motion-1"], binary.HikMotionDetector)
        # Existing motion semantics remain unchanged on non-trigger statuses.
        zones[1].status = Status.OFFLINE
        assert harness["entities"]["entry-a-motion-1"].is_on is False
        assert harness["entities"]["entry-a-motion-1"].available is True
        # Output stays a relay switch only.
        assert "entry-a-relay-20" in harness["entities"]
        assert isinstance(harness["entities"]["entry-a-relay-20"], switch.HikRelaySwitch)
    finally:
        harness["unload"]()

    # Unparsed raw strings on zone or config are rejected for both discovery and live reads.
    raw_zone = SimpleNamespace(
        id=11, name="Raw strings", status="trigger",
        detector_type="other", access_module_type="localTransmitter",
        zone_attrib="wired", model=None, version=None,
        magnet_open_status=None, magnet_shock_current_status=None,
        tamper_evident=None, bypassed=None, armed=None, alarm=None,
        stay_away=None, is_via_repeater=None, charge=None,
    )
    raw_config = SimpleNamespace(
        detector_type="other", access_module_type="localTransmitter", zone_attrib="wired"
    )
    assert list(binary._zone_entities(raw_zone, DetectorType.OTHER, raw_config)) == []
    raw_coordinator = SimpleNamespace(
        device_name="AX M2H", zones={11: raw_zone}, devices={11: raw_config},
        last_update_success=True,
    )
    raw_entity = binary.HikZoneActivity(raw_coordinator, raw_zone, "entry-a")
    assert raw_entity.is_on is None
    assert raw_entity.available is False

    # Direct call with an explicit non-other detector argument never yields activity.
    confirmed_zone = model.Zone.from_dict(_zone_dict(12, status="online"))
    assert "activity" not in dict(
        binary._zone_entities(confirmed_zone, DetectorType.PIR_DETECTOR, None)
    )


def test_status_mapping_and_invalid_values() -> None:
    """trigger -> on, online -> off, all other statuses and invalid values -> unavailable."""
    zone = model.Zone.from_dict(_zone_dict(0, status="online"))
    config = model.ZoneConfig.from_dict(_config_dict(0))
    coordinator = SimpleNamespace(
        device_name="AX M2H", zones={0: zone}, devices={0: config}, last_update_success=True
    )
    entity = binary.HikZoneActivity(coordinator, zone, "entry-a")

    assert entity.is_on is False
    assert entity.available is True

    zone.status = Status.TRIGGER
    assert entity.is_on is True
    assert entity.available is True

    for unavailable_status in (
        Status.OFFLINE,
        Status.BREAK_DOWN,
        Status.HEART_BEAT_ABNORMAL,
        Status.NOT_RELATED,
    ):
        zone.status = unavailable_status
        assert entity.is_on is None
        assert entity.available is False

    for invalid in (None, "trigger", "online", "offline", True, False, 1, 0, ""):
        zone.status = invalid
        assert entity.is_on is None
        assert entity.available is False

    # Rejected status parsed by Zone.from_dict becomes None -> unavailable.
    rejected = model.Zone.from_dict(_zone_dict(0, status="unrecognized-panel-status"))
    assert rejected.status is None
    coordinator.zones = {0: rejected}
    assert entity.is_on is None
    assert entity.available is False

    # Recovery on the same entity.
    zone.status = Status.ONLINE
    coordinator.zones = {0: zone}
    assert entity.is_on is False
    assert entity.available is True


def test_current_snapshot_eligibility_loss_and_recovery() -> None:
    """Losing confirmation or introducing a conflict in a later snapshot marks unavailable."""
    zone = model.Zone.from_dict(_zone_dict(0, status="trigger"))
    config = model.ZoneConfig.from_dict(_config_dict(0))
    coordinator = SimpleNamespace(
        device_name="AX M2H", zones={0: zone}, devices={0: config}, last_update_success=True
    )
    entity = binary.HikZoneActivity(coordinator, zone, "entry-a")
    assert entity.is_on is True
    assert entity.available is True

    # Config changes to PIR -> authoritative conflict -> unavailable.
    coordinator.devices = {
        0: model.ZoneConfig.from_dict(_config_dict(0, detectorType="passiveInfraredDetector"))
    }
    assert entity.is_on is None
    assert entity.available is False

    # Config changes to external module -> unavailable.
    coordinator.devices = {
        0: model.ZoneConfig.from_dict(_config_dict(0, accessModuleType="eightWiredZone"))
    }
    assert entity.is_on is None
    assert entity.available is False

    # Zone changes to wireless -> unavailable.
    coordinator.devices = {0: config}
    coordinator.zones = {0: model.Zone.from_dict(_zone_dict(0, status="trigger", zoneAttrib="wireless"))}
    assert entity.is_on is None
    assert entity.available is False

    # Both zone and config drop confirmation fields -> unavailable.
    coordinator.devices = {}
    coordinator.zones = {0: model.Zone.from_dict({"id": 0, "name": "Bare", "status": "trigger"})}
    assert entity.is_on is None
    assert entity.available is False

    # Restoring confirmation on the current snapshot recovers the exact same entity.
    coordinator.devices = {0: config}
    coordinator.zones = {0: model.Zone.from_dict(_zone_dict(0, status="online"))}
    assert entity.is_on is False
    assert entity.available is True


def test_zone_identity_stays_zone_id_not_channel_across_channel_changes() -> None:
    """Identity and reads stay bound to zone.id even when module_channel changes."""
    zone_first = model.Zone.from_dict(_zone_dict(4, moduleChannel=1, status="online"))
    config_first = model.ZoneConfig.from_dict(_config_dict(4, moduleChannel=1))
    harness = _make_harness(zones={4: zone_first}, devices={4: config_first})
    try:
        entity = harness["entities"]["entry-a-activity-4"]
        assert entity.unique_id == "entry-a-activity-4"
        assert entity.entity_id == "binary_sensor.panel_m2h_activity_4"
        assert entity.device_info["identifiers"] == {(DOMAIN, "entry-a-4")}
        assert entity.is_on is False
        assert entity.available is True

        # Refresh changes moduleChannel to 0 and then to 7; zone id stays 4.
        for channel, status_str, expected in ((0, "trigger", True), (7, "online", False)):
            harness["coordinator"].zones = {
                4: model.Zone.from_dict(_zone_dict(4, moduleChannel=channel, status=status_str))
            }
            harness["coordinator"].devices = {
                4: model.ZoneConfig.from_dict(_config_dict(4, moduleChannel=channel))
            }
            harness["update"]()
            assert len(_activities(harness["entities"])) == 1
            assert entity.unique_id == "entry-a-activity-4"
            assert entity.entity_id == "binary_sensor.panel_m2h_activity_4"
            assert entity.device_info["identifiers"] == {(DOMAIN, "entry-a-4")}
            assert entity.is_on is expected
            assert entity.available is True
    finally:
        harness["unload"]()


def test_late_discovery_missing_failed_and_recovered_refreshes() -> None:
    """Late zone and late fields discover once; failed/missing become unavailable and recover."""
    harness = _make_harness(zones={}, devices={}, last_update_success=True)
    coordinator = harness["coordinator"]
    entities = harness["entities"]
    registry = harness["registry"]
    try:
        assert _activities(entities) == []

        # 1. Zone 0 arrives during a failed refresh -> must NOT register yet.
        coordinator.zones = {0: model.Zone.from_dict(_zone_dict(0, status="online"))}
        coordinator.last_update_success = False
        harness["update"]()
        assert "entry-a-activity-0" not in entities

        # 2. Refresh succeeds -> discovered once.
        coordinator.last_update_success = True
        harness["update"]()
        assert "entry-a-activity-0" in entities
        activity_0 = entities["entry-a-activity-0"]
        assert activity_0.is_on is False
        assert activity_0.available is True

        # 3. Zone 1 initially has status only (no detectorType/accessModuleType) -> no activity yet.
        coordinator.zones[1] = model.Zone.from_dict({"id": 1, "name": "Late fields", "status": "online"})
        harness["update"]()
        assert "entry-a-status-1" in entities
        assert "entry-a-activity-1" not in entities
        writes_before = len(registry.calls)

        # Confirmation fields arrive late via config -> activity added once without new device write.
        coordinator.devices[1] = model.ZoneConfig.from_dict(_config_dict(1))
        harness["update"]()
        assert "entry-a-activity-1" in entities
        assert len(registry.calls) == writes_before
        assert entities["entry-a-activity-1"].is_on is False
        assert entities["entry-a-activity-1"].available is True

        # 4. Zone 2 initially confirmed but missing status -> no activity until status arrives.
        coordinator.zones[2] = model.Zone.from_dict(
            {"id": 2, "name": "Late status", "detectorType": "other", "accessModuleType": "localTransmitter"}
        )
        harness["update"]()
        assert "entry-a-activity-2" not in entities
        coordinator.zones[2] = model.Zone.from_dict(_zone_dict(2, status="offline"))
        harness["update"]()
        assert "entry-a-activity-2" in entities
        activity_2 = entities["entry-a-activity-2"]
        assert activity_2.is_on is None
        assert activity_2.available is False

        # Zone 2 transitions offline -> trigger on the same entity, no duplicates.
        coordinator.zones[2] = model.Zone.from_dict(_zone_dict(2, status="trigger"))
        harness["update"]()
        assert entities["entry-a-activity-2"] is activity_2
        assert activity_2.is_on is True
        assert activity_2.available is True

        # 5. Failed refresh makes existing activity unavailable despite cached snapshot.
        coordinator.last_update_success = False
        assert activity_0.available is False
        assert activity_2.available is False

        # 6. Missing zone / malformed zone map makes activity unavailable.
        coordinator.last_update_success = True
        other_pir = model.Zone.from_dict({
            "id": 99, "name": "Hall PIR", "status": "online",
            "detectorType": "passiveInfraredDetector", "zoneAttrib": "wireless",
        })
        for bad_zones in (None, {}, {99: other_pir}, []):
            coordinator.zones = bad_zones
            harness["update"]()
            assert activity_0.is_on is None
            assert activity_0.available is False

        # 7. Recovery on the same entity with no duplicate registration.
        coordinator.zones = {0: model.Zone.from_dict(_zone_dict(0, status="trigger"))}
        harness["update"]()
        assert entities["entry-a-activity-0"] is activity_0
        assert activity_0.is_on is True
        assert activity_0.available is True
        assert len(_activities(entities)) == 3
    finally:
        harness["unload"]()


class _SyntheticPanel:
    """In-memory panel client supporting only the documented read endpoints."""

    def __init__(self, number: int) -> None:
        self.host = f"synthetic-panel-{number}.invalid"
        self.mac = f"00:11:22:33:55:0{number}"
        self.zone_configs: list[dict[str, Any]] = []
        self.zones: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self.fail = False

    def get_interface_mac_address(self, number: int) -> str:
        assert number == 1
        self.calls.append("interface")
        return self.mac

    def build_url(self, url: str, as_json: bool) -> str:
        return url

    def make_request(self, endpoint: str, method: str, data: Any, as_json: bool) -> Any:
        assert method == "GET" and data is None
        name = endpoint.rsplit("/", 1)[-1]
        self.calls.append(name)
        if name == "exDevStatus" and self.fail:
            raise ConnectionError("synthetic failure")
        content = {
            "deviceInfo": {},
            "zones": {"List": self.zone_configs},
            "outputs": {},
            "capabilities": {"HostControlCap": {}},
            "exDevStatus": {"ExDevStatus": {}},
            "acPowerStatus": {"ACPowerStatus": {"connect": "normal"}},
            "batteries": {"BatteryList": []},
        }[name]
        return SimpleNamespace(
            status_code=200,
            json=lambda: content,
            text="<DeviceInfo><deviceName>Shared Panel</deviceName><model>DS-PWA96-M2H-WE</model></DeviceInfo>",
        )

    def peripherals_status(self) -> dict[str, Any]:
        return self.make_request("exDevStatus", "GET", None, True).json()

    def subsystem_status(self) -> dict[str, Any]:
        self.calls.append("areas")
        return {"SubSysList": []}

    def zone_status(self) -> dict[str, Any]:
        self.calls.append("zone_status")
        return {"ZoneList": self.zones}

    def host_status(self) -> dict[str, Any]:
        self.calls.append("host")
        return {"HostStatus": {"faultNum": 0}}


def _real_entry(panel: _SyntheticPanel) -> ConfigEntry:
    data = config_flow.CONFIGURE_SCHEMA({
        integration.CONF_HOST: panel.host,
        integration.CONF_USERNAME: "admin",
        integration.CONF_PASSWORD: "secret",
        integration.CONF_CODE: "",
    })
    return ConfigEntry(
        version=2,
        minor_version=1,
        domain=REAL_DOMAIN,
        title="Shared Panel",
        data=data,
        options={},
        source=SOURCE_USER,
        unique_id=None,
        discovery_keys={},
        subentries_data=[],
    )


def test_real_ha_entry_isolation_zero_id_transitions_and_no_extra_io(tmp_path) -> None:
    """Two same-named entries stay isolated with zone 0, real HA states, and 6 reads/refresh."""
    asyncio.run(_exercise_real_ha(tmp_path))


async def _exercise_real_ha(folder) -> None:
    hass, device_reg, entity_reg = await _load(folder)
    platforms: list[EntityPlatform] = []
    panels = [_SyntheticPanel(1), _SyntheticPanel(2)]
    for panel in panels:
        panel.zone_configs = [{"Zone": _config_dict(0, zoneName="Wired door", moduleChannel=1)}]
        panel.zones = [{"Zone": _zone_dict(0, name="Wired door", status="online", moduleChannel=1)}]
    entries = [_real_entry(panel) for panel in panels]
    clients = {panel.host: panel for panel in panels}

    async def forward(entry: ConfigEntry, _platforms) -> None:
        client = clients[entry.data[integration.CONF_HOST]]
        before = client.calls.copy()
        for domain, module in (
            ("alarm_control_panel", real_alarm_control_panel),
            ("sensor", real_sensor),
            ("binary_sensor", real_binary_sensor),
        ):
            platform = EntityPlatform(
                hass=hass,
                logger=logging.getLogger(__name__),
                domain=domain,
                platform_name=REAL_DOMAIN,
                platform=module,
                scan_interval=timedelta(seconds=30),
                entity_namespace=None,
            )
            platforms.append(platform)
            assert await platform.async_setup_entry(entry)
        # Platform setup performs zero extra I/O.
        assert client.calls == before

    def reg_row(index: int, domain: str, suffix: str):
        key = f"{entries[index].entry_id}-{suffix}"
        entity_id = entity_reg.async_get_entity_id(domain, REAL_DOMAIN, key)
        assert entity_id is not None
        return entity_reg.async_get(entity_id)

    async def refresh(index: int) -> None:
        coordinator = hass.data[REAL_DOMAIN][entries[index].entry_id][DATA_COORDINATOR]
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    try:
        with (
            patch.object(
                integration.hikaxpro,
                "HikAxPro",
                side_effect=lambda host, *a, **k: clients[host],
            ),
            patch.object(hass.config_entries, "async_forward_entry_setups", side_effect=forward),
        ):
            for entry in entries:
                hass.config_entries._entries[entry.entry_id] = entry
                assert await integration.async_setup_entry(hass, entry)

            act_0 = reg_row(0, "binary_sensor", "activity-0")
            act_1 = reg_row(1, "binary_sensor", "activity-0")
            status_0 = reg_row(0, "sensor", "status-0")
            status_1 = reg_row(1, "sensor", "status-0")

            # Entry isolation and shared zone device on each entry.
            assert act_0.unique_id == f"{entries[0].entry_id}-activity-0"
            assert act_1.unique_id == f"{entries[1].entry_id}-activity-0"
            assert act_0.entity_id != act_1.entity_id
            assert act_0.device_id == status_0.device_id
            assert act_1.device_id == status_1.device_id
            assert act_0.device_id != act_1.device_id
            assert device_reg.async_get(act_0.device_id).config_entries == {entries[0].entry_id}
            assert device_reg.async_get(act_1.device_id).config_entries == {entries[1].entry_id}
            assert (
                entity_reg.async_get_entity_id("binary_sensor", REAL_DOMAIN, f"{entries[0].entry_id}-motion-0")
                is None
            )

            # Initial state: online -> off, no device_class.
            state_0 = hass.states.get(act_0.entity_id)
            state_1 = hass.states.get(act_1.entity_id)
            assert state_0.state == "off"
            assert state_1.state == "off"
            assert state_0.attributes.get("device_class") is None

            # Trigger on panel 0 only; panel 1 stays off; exactly 6 logical reads.
            panels[0].calls.clear()
            panels[1].calls.clear()
            panels[0].zones = [
                {"Zone": _zone_dict(0, name="Wired door", status="trigger", moduleChannel=5)}
            ]
            await refresh(0)
            assert panels[0].calls == [
                "areas", "zone_status", "exDevStatus", "host", "acPowerStatus", "batteries"
            ]
            assert panels[1].calls == []
            assert hass.states.get(act_0.entity_id).state == "on"
            assert hass.states.get(act_1.entity_id).state == "off"

            # Non-online/non-trigger statuses become unavailable on panel 0 only.
            for bad_status in ("offline", "breakDown", "heartbeatAbnormal", "notRelated"):
                panels[0].zones = [{"Zone": _zone_dict(0, name="Wired door", status=bad_status)}]
                await refresh(0)
                assert hass.states.get(act_0.entity_id).state == "unavailable"
                assert hass.states.get(act_1.entity_id).state == "off"

            # Missing zone -> unavailable.
            panels[0].zones = []
            await refresh(0)
            assert hass.states.get(act_0.entity_id).state == "unavailable"
            assert hass.states.get(act_1.entity_id).state == "off"

            # Failed refresh -> unavailable.
            panels[0].zones = [{"Zone": _zone_dict(0, name="Wired door", status="trigger")}]
            panels[0].fail = True
            await refresh(0)
            assert hass.states.get(act_0.entity_id).state == "unavailable"
            assert hass.states.get(act_1.entity_id).state == "off"

            # Recovery on the exact same entity_id and device_id.
            panels[0].fail = False
            await refresh(0)
            assert reg_row(0, "binary_sensor", "activity-0").entity_id == act_0.entity_id
            assert reg_row(0, "binary_sensor", "activity-0").device_id == act_0.device_id
            assert hass.states.get(act_0.entity_id).state == "on"
            assert hass.states.get(act_1.entity_id).state == "off"

            # Current snapshot eligibility lost (detector becomes PIR) -> unavailable.
            panels[0].zones = [
                {"Zone": _zone_dict(0, name="Wired door", status="trigger", detectorType="passiveInfraredDetector")}
            ]
            await refresh(0)
            assert hass.states.get(act_0.entity_id).state == "unavailable"

            # Eligibility restored -> recovers on same entity.
            panels[0].zones = [{"Zone": _zone_dict(0, name="Wired door", status="online")}]
            await refresh(0)
            assert hass.states.get(act_0.entity_id).state == "off"
            assert reg_row(0, "binary_sensor", "activity-0").entity_id == act_0.entity_id
    finally:
        for platform in platforms:
            await platform.async_reset()
        for entry in entries:
            await entry._async_process_on_unload(hass)
        await hass.async_stop(force=True)
