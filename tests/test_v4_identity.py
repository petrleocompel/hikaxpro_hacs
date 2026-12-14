"""Runtime unique_ids use the config entry id. Entity ids stay name-based.

Synthetic coordinators only. No panel, network, registry migration, or commands.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

from .ha_platforms import load_platforms

loaded = load_platforms()
binary = loaded.binary
sensor = loaded.sensor
button = loaded.button
switch = loaded.switch
peripheral = loaded.peripheral
model = loaded.model
DOMAIN = loaded.const.DOMAIN

DEVICE_NAME = "AX PRO"
ENTRY_A = "entry-a"
ENTRY_B = "entry-b"
MAC_A = "001122334455"
MAC_B = "aabbccddeeff"
DEVICE_ID = 0
VALID_ENTITY_ID = re.compile(r"^(binary_sensor|sensor|switch|button)\.[a-z0-9_]+$")


def _coordinator(mac: str) -> SimpleNamespace:
    zone = model.Zone.from_dict(
        {
            "id": DEVICE_ID,
            "name": "Office Door",
            "status": "online",
            "armed": True,
            "alarm": False,
            "bypassed": False,
            "tamperEvident": False,
            "stayAway": False,
            "isViaRepeater": False,
            "charge": "normal",
            "chargeValue": 80,
            "signal": 40,
            "temperature": 21,
            "humidity": 40,
            "model": "0x00001",
        }
    )
    siren = model.Siren.from_dict(
        {
            "id": DEVICE_ID,
            "name": "Hall siren",
            "status": "off",
            "tamperEvident": False,
            "charge": "normal",
            "chargeValue": 70,
            "signal": 30,
            "temperature": 22,
            "isViaRepeater": False,
            "abnormalOrNot": False,
            "mainPowerSupply": True,
        }
    )
    repeater = model.Repeater.from_dict(
        {
            "id": DEVICE_ID,
            "name": "Hall repeater",
            "status": "online",
            "tamperEvident": False,
            "charge": "normal",
            "chargeValue": 80,
            "signal": 25,
            "temperature": 20,
            "mainPowerSupply": True,
        }
    )
    keypad = model.Keypad.from_dict(
        {
            "id": DEVICE_ID,
            "name": "Hall keypad",
            "status": "online",
            "tamperEvident": False,
            "charge": "normal",
            "chargeValue": 60,
            "isViaRepeater": False,
        }
    )
    extension = model.ExtensionModule.from_dict(
        {
            "id": DEVICE_ID,
            "name": "Hall extension",
            "status": "online",
            "tamperEvident": False,
            "charge": "normal",
            "type": "wired",
        }
    )
    remote = model.Remote.from_dict(
        {"id": DEVICE_ID, "name": "Hall fob", "charge": "normal", "model": "0x81000"}
    )
    return SimpleNamespace(
        device_name=DEVICE_NAME,
        device_model="AX PRO",
        mac=mac,
        last_update_success=True,
        zones={DEVICE_ID: zone},
        sirens={DEVICE_ID: siren},
        repeaters={DEVICE_ID: repeater},
        keypads={DEVICE_ID: keypad},
        extensions={DEVICE_ID: extension},
        remotes={DEVICE_ID: remote},
        relays_status={},
        hub_batteries=[{"id": DEVICE_ID, "percent": 90, "status": "normal", "voltage": 3}],
        ac_power_status=None,
        host_status_node=None,
        siren_control_supported={},
        one_key_alarm_supported=True,
        zone=zone,
    )


def _entities(coordinator: SimpleNamespace, entry_id: str) -> list[Any]:
    zone = coordinator.zone
    relay = model.RelaySwitchConf(id=DEVICE_ID, name="Hall output")
    entities: list[Any] = [
        binary.HikArmedInfo(coordinator, zone, entry_id),
        binary.HikAlarmInfo(coordinator, zone, entry_id),
        binary.HikBinaryBatteryInfo(coordinator, zone, entry_id),
        binary.HikMagneticContactDetector(coordinator, zone, entry_id),
        binary.HikMagnetOpenDetector(coordinator, zone, entry_id),
        binary.HikMagnetTiltDetector(coordinator, zone, entry_id),
        binary.HikMagnetShockDetector(coordinator, zone, entry_id),
        binary.HikMotionDetector(coordinator, zone, entry_id),
        binary.HikTamperDetection(coordinator, zone, entry_id),
        binary.HikBypassDetection(coordinator, zone, entry_id),
        binary.HikStayAwayInfo(coordinator, zone, entry_id),
        binary.HikIsViaRepeaterInfo(coordinator, zone, entry_id),
        sensor.HikTemperature(coordinator, zone, entry_id),
        sensor.HikHumidity(coordinator, zone, entry_id),
        sensor.HikBatteryInfo(coordinator, zone, entry_id),
        sensor.HikChargeStatus(coordinator, zone, entry_id),
        sensor.HikSignalInfo(coordinator, zone, entry_id),
        sensor.HikStatusInfo(coordinator, zone, entry_id),
        switch.HikRelaySwitch(coordinator, relay, entry_id),
        switch.HikSirenSwitch(coordinator, DEVICE_ID, entry_id),
        button.HikOneKeyAlarmButton(coordinator, entry_id),
        button.HikOneKeyAlarmClearButton(coordinator, entry_id),
    ]
    entities.extend(binary.build_siren_binary_sensors(coordinator, entry_id))
    entities.extend(sensor.build_siren_sensors(coordinator, entry_id))
    entities.extend(peripheral.build_peripheral_binary_sensors(coordinator, entry_id))
    entities.extend(peripheral.build_peripheral_sensors(coordinator, entry_id))
    entities.extend(sensor.build_host_sensors(coordinator, entry_id))
    entities.extend(binary.build_host_binary_sensors(coordinator, entry_id))
    return entities


def test_external_magnet_uses_the_same_zone_key_as_the_contact_variant():
    for entry_id, mac in ((ENTRY_A, MAC_A), (ENTRY_B, MAC_B)):
        coordinator = _coordinator(mac)
        contact = binary.HikMagneticContactDetector(coordinator, coordinator.zone, entry_id)
        coordinator.device_name = "Renamed"
        external = binary.HikWirelessExtMagnetDetector(coordinator, coordinator.zone, entry_id)
        assert external.unique_id == contact.unique_id == f"{entry_id}-magnet-0"
        assert external.entity_id == "binary_sensor.renamed_magnet_0"


def _by_unique_id(entities: list[Any]) -> dict[str, Any]:
    found = {entity.unique_id: entity for entity in entities}
    assert len(found) == len(entities)
    return found


def _expected(entry_id: str) -> dict[str, str]:
    prefix = f"{entry_id}-"
    return {
        "armed": f"{prefix}armed-0",
        "alarm": f"{prefix}alarm-0",
        "battery_low": f"{prefix}battery-low-0",
        "magnet": f"{prefix}magnet-0",
        "magnet_open": f"{prefix}magnet-open-0",
        "magnet_tilt": f"{prefix}magnet-tilt-0",
        "magnet_shock": f"{prefix}magnet-shock-0",
        "motion": f"{prefix}motion-0",
        "tamper": f"{prefix}tamper-0",
        "bypass": f"{prefix}bypass-0",
        "stayaway": f"{prefix}stayaway-0",
        "isviarepeater": f"{prefix}isviarepeater-0",
        "temp": f"{prefix}temp-0",
        "humid": f"{prefix}humid-0",
        "battery": f"{prefix}battery-0",
        "charge": f"{prefix}charge-0",
        "signal": f"{prefix}signal-0",
        "status": f"{prefix}status-0",
        "relay": f"{prefix}relay-0",
        "siren_control": f"{prefix}siren-control-0",
        "siren_tamper": f"{prefix}siren-0-tamper",
        "siren_temperature": f"{prefix}siren-0-temperature",
        "siren_battery": f"{prefix}siren-0-battery",
        "siren_battery_low": f"{prefix}siren-0-battery-low",
        "repeater_battery_low": f"{prefix}repeater-0-battery-low",
        "repeater_battery": f"{prefix}repeater-0-battery",
        "keypad_tamper": f"{prefix}keypad-0-tamper",
        "extension_status": f"{prefix}extension-0-status",
        "remote": f"{prefix}remote-0-battery-low",
        "ac": f"{prefix}ac-power",
        "host_status": f"{prefix}host-status",
        "host_fault": f"{prefix}host-fault-count",
        "host_tamper": f"{prefix}host-tamper",
        "hub_battery": f"{prefix}hub-battery-0",
        "hub_status": f"{prefix}hub-battery-status-0",
        "hub_voltage": f"{prefix}hub-battery-voltage-0",
        "one_key": f"{prefix}one-key-alarm",
        "one_key_clear": f"{prefix}one-key-alarm-clear",
    }


def test_same_numeric_ids_stay_distinct_across_devices_and_platforms() -> None:
    """Id 0 keeps its suffix on every platform and does not collide."""
    coordinator = _coordinator(MAC_A)
    entities = _entities(coordinator, ENTRY_A)
    by_unique_id = _by_unique_id(entities)
    expected = _expected(ENTRY_A)

    assert set(expected.values()) <= set(by_unique_id)
    assert all(unique_id.startswith(f"{ENTRY_A}-") for unique_id in by_unique_id)
    assert all(DEVICE_NAME not in unique_id for unique_id in by_unique_id)
    assert len(set(expected.values())) == len(expected)

    armed = by_unique_id[expected["armed"]]
    battery = by_unique_id[expected["battery"]]
    battery_low = by_unique_id[expected["battery_low"]]
    relay = by_unique_id[expected["relay"]]
    siren_tamper = by_unique_id[expected["siren_tamper"]]
    siren_battery = by_unique_id[expected["siren_battery"]]
    siren_control = by_unique_id[expected["siren_control"]]
    repeater_low = by_unique_id[expected["repeater_battery_low"]]
    repeater_battery = by_unique_id[expected["repeater_battery"]]
    remote = by_unique_id[expected["remote"]]
    host_status = by_unique_id[expected["host_status"]]
    zone_device = {(DOMAIN, f"{ENTRY_A}-{DEVICE_ID}")}
    siren_device = {(DOMAIN, f"{ENTRY_A}-siren-{DEVICE_ID}")}
    repeater_device = {(DOMAIN, f"{ENTRY_A}-repeater-{DEVICE_ID}")}

    assert armed.device_info["identifiers"] == zone_device
    assert battery.device_info["identifiers"] == zone_device
    assert battery_low.device_info["identifiers"] == zone_device
    assert "via_device" not in armed.device_info
    assert relay._attr_device_info["identifiers"] == {
        (DOMAIN, f"{ENTRY_A}-relay-{DEVICE_ID}")
    }
    assert relay._attr_device_info["via_device"] == (DOMAIN, MAC_A)
    assert relay._attr_device_info["identifiers"] != zone_device
    assert siren_tamper.device_info["identifiers"] == siren_device
    assert siren_battery.device_info["identifiers"] == siren_device
    assert siren_tamper.device_info["via_device"] == (DOMAIN, MAC_A)
    assert siren_control._attr_device_info["identifiers"] == siren_device
    assert siren_control._attr_device_info["via_device"] == (DOMAIN, MAC_A)
    assert repeater_low.device_info["identifiers"] == repeater_device
    assert repeater_battery.device_info["identifiers"] == repeater_device
    assert repeater_low.device_info["via_device"] == (DOMAIN, MAC_A)
    assert remote.device_info["identifiers"] == {(DOMAIN, f"{ENTRY_A}-remote-{DEVICE_ID}")}
    assert remote.device_info["via_device"] == (DOMAIN, MAC_A)
    assert host_status.device_info["identifiers"] == {(DOMAIN, MAC_A)}
    assert by_unique_id[expected["one_key"]]._attr_device_info["identifiers"] == {
        (DOMAIN, MAC_A)
    }


def test_unique_ids_stay_stable_when_the_panel_is_renamed() -> None:
    """A new panel name changes neither unique_id nor an already assigned entity_id."""
    coordinator = _coordinator(MAC_A)
    original = _entities(coordinator, ENTRY_A)
    before = [(entity.unique_id, entity.entity_id) for entity in original]
    identifiers = [
        entity.device_info["identifiers"]
        for entity in original
        if not isinstance(entity, (switch.HikRelaySwitch, switch.HikSirenSwitch))
        and not isinstance(
            entity,
            (button.HikOneKeyAlarmButton, button.HikOneKeyAlarmClearButton),
        )
    ]

    coordinator.device_name = "Office:Hub"
    assert [(entity.unique_id, entity.entity_id) for entity in original] == before
    rebuilt = _entities(coordinator, ENTRY_A)
    assert [entity.unique_id for entity in rebuilt] == [entity.unique_id for entity in original]
    assert all("Office" not in entity.unique_id for entity in rebuilt)
    assert all(entity.unique_id.startswith(f"{ENTRY_A}-") for entity in rebuilt)
    assert rebuilt[0].entity_id == "binary_sensor.office_hub_armed_0"
    assert rebuilt[0].unique_id == f"{ENTRY_A}-armed-0"
    renamed_identifiers = [
        entity.device_info["identifiers"]
        for entity in rebuilt
        if not isinstance(entity, (switch.HikRelaySwitch, switch.HikSirenSwitch))
        and not isinstance(
            entity,
            (button.HikOneKeyAlarmButton, button.HikOneKeyAlarmClearButton),
        )
    ]
    assert renamed_identifiers == identifiers
    assert original[0].device_info["identifiers"] == {(DOMAIN, f"{ENTRY_A}-{DEVICE_ID}")}


def test_two_same_named_panels_do_not_share_unique_ids() -> None:
    """Identical panel names and device ids stay separate per config entry."""
    left = _entities(_coordinator(MAC_A), ENTRY_A)
    right = _entities(_coordinator(MAC_B), ENTRY_B)
    left_ids = {entity.unique_id for entity in left}
    right_ids = {entity.unique_id for entity in right}

    assert left_ids.isdisjoint(right_ids)
    assert {entity.entity_id for entity in left} == {entity.entity_id for entity in right}
    assert all(unique_id.startswith(f"{ENTRY_A}-") for unique_id in left_ids)
    assert all(unique_id.startswith(f"{ENTRY_B}-") for unique_id in right_ids)
    assert left[0].device_info["identifiers"] == {(DOMAIN, f"{ENTRY_A}-{DEVICE_ID}")}
    assert right[0].device_info["identifiers"] == {(DOMAIN, f"{ENTRY_B}-{DEVICE_ID}")}
    assert left[0].device_info["identifiers"] != right[0].device_info["identifiers"]

    left_relay = next(entity for entity in left if isinstance(entity, switch.HikRelaySwitch))
    right_relay = next(entity for entity in right if isinstance(entity, switch.HikRelaySwitch))
    assert left_relay._attr_device_info["via_device"] == (DOMAIN, MAC_A)
    assert right_relay._attr_device_info["via_device"] == (DOMAIN, MAC_B)
    assert left_relay.unique_id == f"{ENTRY_A}-relay-0"
    assert right_relay.unique_id == f"{ENTRY_B}-relay-0"

    left_host = next(
        entity for entity in left if entity.unique_id == f"{ENTRY_A}-host-status"
    )
    right_host = next(
        entity for entity in right if entity.unique_id == f"{ENTRY_B}-host-status"
    )
    assert left_host.device_info["identifiers"] == {(DOMAIN, MAC_A)}
    assert right_host.device_info["identifiers"] == {(DOMAIN, MAC_B)}


def test_valid_entity_ids_still_come_from_the_panel_name() -> None:
    """Suggested entity ids stay slugs of the panel name, including id 0."""
    coordinator = _coordinator(MAC_A)
    entities = _entities(coordinator, ENTRY_A)
    by_unique_id = _by_unique_id(entities)
    expected = _expected(ENTRY_A)

    assert by_unique_id[expected["armed"]].entity_id == "binary_sensor.ax_pro_armed_0"
    assert by_unique_id[expected["magnet_shock"]].entity_id == (
        "binary_sensor.ax_pro_magnet_shock_0"
    )
    assert by_unique_id[expected["isviarepeater"]].entity_id == (
        "binary_sensor.ax_pro_isviarepeater_0"
    )
    assert by_unique_id[expected["battery"]].entity_id == "sensor.ax_pro_battery_0"
    assert by_unique_id[expected["relay"]].entity_id == "switch.ax_pro_relay_0"
    assert by_unique_id[expected["siren_control"]].entity_id == (
        "switch.ax_pro_siren_control_0"
    )
    assert by_unique_id[expected["remote"]].entity_id == (
        "binary_sensor.ax_pro_remote_0_battery_low"
    )
    assert by_unique_id[expected["ac"]].entity_id == "binary_sensor.ax_pro_ac_power"
    assert by_unique_id[expected["host_status"]].entity_id == "sensor.ax_pro_host_status"
    assert by_unique_id[expected["host_fault"]].entity_id == "sensor.ax_pro_host_fault_count"
    assert by_unique_id[expected["host_tamper"]].entity_id == (
        "binary_sensor.ax_pro_host_tamper"
    )
    assert by_unique_id[expected["hub_battery"]].entity_id == "sensor.ax_pro_hub_battery_0"
    assert by_unique_id[expected["one_key"]].entity_id == "button.ax_pro_one_key_alarm"
    assert by_unique_id[expected["one_key_clear"]].entity_id == (
        "button.ax_pro_one_key_alarm_clear"
    )
    for entity in entities:
        assert VALID_ENTITY_ID.fullmatch(entity.entity_id)
        assert ENTRY_A not in entity.entity_id
        assert entity.entity_id.startswith(
            ("binary_sensor.ax_pro_", "sensor.ax_pro_", "switch.ax_pro_", "button.ax_pro_")
        )


def test_initial_coordinator_collections_are_per_panel():
    def coordinator(mac):
        return loaded.coordinator.HikAxProDataUpdateCoordinator(
            None, SimpleNamespace(host="synthetic"), mac, False, None, False, None, 30
        )

    left, right = coordinator(MAC_A), coordinator(MAC_B)
    for attribute in (
        "sub_systems", "devices", "relays", "relays_status", "sirens", "keypads",
        "repeaters", "extensions", "remotes", "hub_batteries", "siren_control_supported",
    ):
        assert getattr(left, attribute) is not getattr(right, attribute), attribute
