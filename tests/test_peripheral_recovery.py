"""Current-snapshot availability for peripheral and hub-battery diagnostics.

Synthetic coordinator data only. No panel, network, credentials, or commands.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from .ha_platforms import load_platforms

loaded = load_platforms()
peripheral = loaded.peripheral
model = loaded.model
const = loaded.const
host = loaded.sensor.build_host_sensors.__globals__
siren_api = loaded.sensor.build_siren_sensors.__globals__

ENTRY = "entry"
NAN = float("nan")
INF = float("inf")


def _watch(entity: Any) -> Any:
    entity.published = []

    def _write() -> None:
        if hasattr(type(entity), "native_value"):
            entity.published.append((entity.native_value, entity.available))
        else:
            entity.published.append((entity.is_on, entity.available))

    entity.async_write_ha_state = _write
    return entity


def _coordinator(**overrides: Any) -> SimpleNamespace:
    payload: dict[str, Any] = {
        "device_name": "AX PRO",
        "device_model": "AX PRO",
        "mac": "001122334455",
        "last_update_success": True,
        "keypads": {},
        "repeaters": {},
        "extensions": {},
        "sirens": {},
        "remotes": {},
        "hub_batteries": [],
        "host_status_node": None,
        "ac_power_status": None,
        "polls": [],
    }
    payload.update(overrides)
    coordinator = SimpleNamespace(**payload)

    def _poll(name: str):
        def _call(*_args: Any, **_kwargs: Any) -> None:
            coordinator.polls.append(name)
            raise AssertionError(name)

        return _call

    for name in ("peripherals_status", "host_status", "zone_status", "_update_data"):
        setattr(coordinator, name, _poll(name))
    return coordinator


def _keypad(**overrides: Any) -> Any:
    body: dict[str, Any] = {
        "id": 0,
        "name": "Hall keypad",
        "status": "online",
        "tamperEvident": False,
        "charge": "normal",
        "chargeValue": 0,
        "signal": 0,
        "temperature": 0,
        "isViaRepeater": False,
        "model": "0x00026",
        "version": "V1.0.0",
    }
    body.update(overrides)
    return model.Keypad.from_dict(body)


def _repeater(**overrides: Any) -> Any:
    body: dict[str, Any] = {
        "id": 0,
        "name": "Hall repeater",
        "status": "online",
        "tamperEvident": False,
        "charge": "normal",
        "chargeValue": 0,
        "signal": 0,
        "temperature": 0,
        "mainPowerSupply": False,
        "model": "0x00026",
        "version": "V1.0.0",
    }
    body.update(overrides)
    return model.Repeater.from_dict(body)


def _extension(**overrides: Any) -> Any:
    body: dict[str, Any] = {
        "id": 0,
        "name": "Hall extension",
        "status": "offline",
        "tamperEvident": False,
        "charge": "lowPower",
        "type": "wired",
        "version": "V1.0.0",
    }
    body.update(overrides)
    return model.ExtensionModule.from_dict(body)


def _siren(**overrides: Any) -> Any:
    body: dict[str, Any] = {
        "id": 0,
        "name": "Hall siren",
        "status": "off",
        "tamperEvident": False,
        "charge": "normal",
        "chargeValue": 0,
        "signal": 0,
        "temperature": 0,
        "isViaRepeater": False,
        "abnormalOrNot": False,
        "mainPowerSupply": False,
        "model": "0x00026",
        "version": "V1.0.0",
    }
    body.update(overrides)
    return model.Siren.from_dict(body)


def _by_unique_id(items: list[Any]) -> dict[str, Any]:
    found = {item.unique_id: item for item in items}
    assert len(found) == len(items)
    return found


def _diagnostics(coordinator: SimpleNamespace) -> dict[str, Any]:
    items: list[Any] = []
    items.extend(peripheral.build_peripheral_binary_sensors(coordinator, ENTRY))
    items.extend(peripheral.build_peripheral_sensors(coordinator, ENTRY))
    items.extend(loaded.binary.build_siren_binary_sensors(coordinator, ENTRY))
    items.extend(loaded.sensor.build_siren_sensors(coordinator, ENTRY))
    items.extend(loaded.sensor.build_host_sensors(coordinator, ENTRY))
    return _by_unique_id(items)


def test_metadata_ids_and_zero_false_values_are_preserved() -> None:
    """Public ids, names, and device links stay put, including false and 0."""
    coordinator = _coordinator(
        keypads={0: _keypad()},
        repeaters={0: _repeater()},
        extensions={0: _extension()},
        sirens={0: _siren()},
        hub_batteries=[{"id": 0, "percent": 0, "status": "normal", "voltage": 0}],
    )
    found = _diagnostics(coordinator)
    assert coordinator.polls == []

    expected = {
        f"{ENTRY}-keypad-0-tamper": (False, "binary_sensor.ax_pro_keypad_0_tamper", "Tamper"),
        f"{ENTRY}-keypad-0-isviarepeater": (
            False,
            "binary_sensor.ax_pro_keypad_0_isviarepeater",
            "Via repeater",
        ),
        f"{ENTRY}-keypad-0-online": (True, "binary_sensor.ax_pro_keypad_0_online", "Online"),
        f"{ENTRY}-keypad-0-battery-low": (
            False,
            "binary_sensor.ax_pro_keypad_0_battery_low",
            "Battery low",
        ),
        f"{ENTRY}-keypad-0-temperature": (0, "sensor.ax_pro_keypad_0_temperature", "Temperature"),
        f"{ENTRY}-keypad-0-signal": (0, "sensor.ax_pro_keypad_0_signal", "Signal"),
        f"{ENTRY}-keypad-0-battery": (0, "sensor.ax_pro_keypad_0_battery", "Battery"),
        f"{ENTRY}-keypad-0-status": ("online", "sensor.ax_pro_keypad_0_status", "Status"),
        f"{ENTRY}-keypad-0-charge": ("normal", "sensor.ax_pro_keypad_0_charge", "Charge status"),
        f"{ENTRY}-repeater-0-mains": (
            False,
            "binary_sensor.ax_pro_repeater_0_mains",
            "Mains power",
        ),
        f"{ENTRY}-repeater-0-battery-low": (
            False,
            "binary_sensor.ax_pro_repeater_0_battery_low",
            "Battery low",
        ),
        f"{ENTRY}-extension-0-online": (
            False,
            "binary_sensor.ax_pro_extension_0_online",
            "Online",
        ),
        f"{ENTRY}-extension-0-battery-low": (
            True,
            "binary_sensor.ax_pro_extension_0_battery_low",
            "Battery low",
        ),
        f"{ENTRY}-extension-0-type": ("wired", "sensor.ax_pro_extension_0_type", "Type"),
        f"{ENTRY}-extension-0-status": (
            "offline",
            "sensor.ax_pro_extension_0_status",
            "Status",
        ),
        f"{ENTRY}-siren-0-tamper": (False, "binary_sensor.ax_pro_siren_0_tamper", "Tamper"),
        f"{ENTRY}-siren-0-abnormal": (False, "binary_sensor.ax_pro_siren_0_abnormal", "Abnormal"),
        f"{ENTRY}-siren-0-mains": (False, "binary_sensor.ax_pro_siren_0_mains", "Mains power"),
        f"{ENTRY}-siren-0-sounding": (False, "binary_sensor.ax_pro_siren_0_sounding", "Sounding"),
        f"{ENTRY}-siren-0-battery-low": (
            False,
            "binary_sensor.ax_pro_siren_0_battery_low",
            "Battery low",
        ),
        f"{ENTRY}-siren-0-temperature": (0, "sensor.ax_pro_siren_0_temperature", "Temperature"),
        f"{ENTRY}-siren-0-battery": (0, "sensor.ax_pro_siren_0_battery", "Battery"),
        f"{ENTRY}-siren-0-status": ("off", "sensor.ax_pro_siren_0_status", "Status"),
        f"{ENTRY}-hub-battery-0": (0, "sensor.ax_pro_hub_battery_0", "Hub battery"),
        f"{ENTRY}-hub-battery-status-0": (
            "normal",
            "sensor.ax_pro_hub_battery_status_0",
            "Hub battery status",
        ),
        f"{ENTRY}-hub-battery-voltage-0": (
            0,
            "sensor.ax_pro_hub_battery_voltage_0",
            "Hub battery voltage",
        ),
    }
    for unique_id, (value, entity_id, name) in expected.items():
        entity = found[unique_id]
        assert entity.entity_id == entity_id
        assert entity.name == name
        assert entity.available is True
        if hasattr(type(entity), "native_value"):
            assert entity.native_value == value
        else:
            assert entity.is_on is value

    keypad = found[f"{ENTRY}-keypad-0-tamper"]
    assert keypad.device_info["identifiers"] == {(const.DOMAIN, f"{ENTRY}-keypad-0")}
    assert keypad.device_info["name"] == "Hall keypad"
    assert keypad.device_info["sw_version"] == "V1.0.0"
    assert keypad.entity_category == peripheral.EntityCategory.DIAGNOSTIC
    assert found[f"{ENTRY}-siren-0-tamper"].entity_category is None
    assert (
        found[f"{ENTRY}-siren-0-battery-low"].entity_category
        == peripheral.EntityCategory.DIAGNOSTIC
    )
    assert found[f"{ENTRY}-siren-0-temperature"].entity_category is None
    assert found[f"{ENTRY}-hub-battery-0"].device_info["identifiers"] == {
        (const.DOMAIN, "001122334455")
    }
    assert coordinator.polls == []


def test_initial_read_uses_the_current_snapshot_not_the_constructor_object() -> None:
    """Siren entities keep the constructor id and read the coordinator copy."""
    stale = _siren(status="on", temperature=11, charge="lowPower", chargeValue=11, signal=4)
    fresh = _siren(status="off", temperature=0, charge="normal", chargeValue=0, signal=0)
    coordinator = _coordinator(sirens={0: fresh})
    sensor_cls = siren_api["HikSirenSensor"]
    binary_cls = siren_api["HikSirenBinary"]
    temperature = _watch(
        sensor_cls(
            coordinator,
            stale,
            ENTRY,
            key="temperature",
            name="Temperature",
            value_fn=lambda siren: siren.temperature,
            device_class=loaded.sensor.SensorDeviceClass.TEMPERATURE,
            unit="°C",
            state_class=loaded.sensor.SensorStateClass.MEASUREMENT,
        )
    )
    sounding = _watch(
        binary_cls(
            coordinator,
            stale,
            ENTRY,
            key="sounding",
            name="Sounding",
            value_fn=lambda siren: siren.status,
            device_class=loaded.binary.BinarySensorDeviceClass.SOUND,
        )
    )
    assert temperature.unique_id == f"{ENTRY}-siren-0-temperature"
    assert temperature.native_value == 0
    assert temperature.available is True
    assert sounding.is_on is False
    assert sounding.available is True
    fresh.temperature = 7
    fresh.status = "on"
    assert temperature.native_value == 7
    assert sounding.is_on is True
    temperature._handle_coordinator_update()
    sounding._handle_coordinator_update()
    assert temperature.published[-1] == (7, True)
    assert sounding.published[-1] == (True, True)
    assert coordinator.polls == []


def test_snapshot_updates_before_and_after_refresh() -> None:
    """Public values track the coordinator without another panel read."""
    keypad = _keypad(temperature=21, signal=5, chargeValue=40, status="online", charge="normal")
    coordinator = _coordinator(keypads={0: keypad})
    found = _diagnostics(coordinator)
    temperature = _watch(found[f"{ENTRY}-keypad-0-temperature"])
    online = _watch(found[f"{ENTRY}-keypad-0-online"])
    battery = _watch(found[f"{ENTRY}-keypad-0-battery"])
    low = _watch(found[f"{ENTRY}-keypad-0-battery-low"])

    keypad.temperature = 0
    keypad.signal = 0
    keypad.charge_value = 0
    keypad.status = "offline"
    keypad.charge = "lowPower"
    assert temperature.native_value == 0
    assert temperature.available is True
    assert found[f"{ENTRY}-keypad-0-signal"].native_value == 0
    assert battery.native_value == 0
    assert online.is_on is False
    assert low.is_on is True
    temperature._handle_coordinator_update()
    online._handle_coordinator_update()
    battery._handle_coordinator_update()
    low._handle_coordinator_update()
    assert temperature.published[-1] == (0, True)
    assert online.published[-1] == (False, True)
    assert battery.published[-1] == (0, True)
    assert low.published[-1] == (True, True)
    assert coordinator.polls == []


def test_missing_record_or_field_is_unavailable_then_recovers() -> None:
    """A missing device or field cannot stay available, and a later row restores it."""
    keypad = _keypad()
    siren = _siren()
    coordinator = _coordinator(keypads={0: keypad}, sirens={0: siren})
    found = _diagnostics(coordinator)
    temperature = _watch(found[f"{ENTRY}-keypad-0-temperature"])
    tamper = _watch(found[f"{ENTRY}-keypad-0-tamper"])
    siren_temp = _watch(found[f"{ENTRY}-siren-0-temperature"])

    for empty in (None, {}, {5: _keypad(id=5)}):
        coordinator.keypads = empty
        assert temperature.native_value is None
        assert temperature.available is False
        temperature._handle_coordinator_update()
        assert temperature.published[-1] == (None, False)

    coordinator.keypads = {0: SimpleNamespace(id=0)}
    assert temperature.native_value is None
    assert tamper.is_on is None
    assert tamper.available is False
    tamper._handle_coordinator_update()
    assert tamper.published[-1] == (None, False)

    keypad.temperature = None
    keypad.tamper_evident = None
    coordinator.keypads = {0: keypad}
    assert temperature.available is False
    assert tamper.available is False

    keypad.temperature = 0
    keypad.tamper_evident = False
    assert temperature.native_value == 0
    assert temperature.available is True
    assert tamper.is_on is False
    assert tamper.available is True
    temperature._handle_coordinator_update()
    assert temperature.published[-1] == (0, True)

    coordinator.sirens = None
    assert siren_temp.native_value is None
    assert siren_temp.available is False
    coordinator.sirens = {0: siren}
    assert siren_temp.native_value == 0
    assert siren_temp.available is True
    assert coordinator.polls == []


@pytest.mark.parametrize(
    "unique_suffix",
    ("keypad-0-temperature", "keypad-0-signal", "keypad-0-battery", "repeater-0-temperature"),
)
def test_invalid_numbers_are_unavailable_and_zero_is_kept(unique_suffix: str) -> None:
    """Bools, NaN, Inf, and numeric strings are not measurements. 0 is."""
    keypad = _keypad()
    repeater = _repeater()
    coordinator = _coordinator(keypads={0: keypad}, repeaters={0: repeater})
    entity = _watch(_diagnostics(coordinator)[f"{ENTRY}-{unique_suffix}"])
    target = keypad if unique_suffix.startswith("keypad") else repeater
    field = {
        "temperature": "temperature",
        "signal": "signal",
        "battery": "charge_value",
    }[unique_suffix.rsplit("-", 1)[-1]]

    for valid in (0, 0.0, 42.5, 100):
        setattr(target, field, valid)
        assert entity.native_value == valid
        assert entity.available is True

    setattr(target, field, -5)
    assert entity.available is (field != "charge_value")
    for invalid in (True, False, NAN, INF, float("-inf"), "0", "22", None):
        setattr(target, field, invalid)
        assert entity.native_value is None
        assert entity.available is False

    setattr(target, field, 0)
    entity._handle_coordinator_update()
    assert entity.published[-1] == (0, True)


def test_unknown_strings_do_not_invent_online_or_battery_state() -> None:
    """Only documented tokens become on or off. Other text stays unknown."""
    keypad = _keypad()
    siren = _siren()
    coordinator = _coordinator(keypads={0: keypad}, sirens={0: siren})
    found = _diagnostics(coordinator)
    online = found[f"{ENTRY}-keypad-0-online"]
    status = found[f"{ENTRY}-keypad-0-status"]
    low = found[f"{ENTRY}-keypad-0-battery-low"]
    charge = found[f"{ENTRY}-keypad-0-charge"]
    sounding = found[f"{ENTRY}-siren-0-sounding"]
    siren_low = found[f"{ENTRY}-siren-0-battery-low"]
    tamper = found[f"{ENTRY}-keypad-0-tamper"]
    mains = found[f"{ENTRY}-siren-0-mains"]

    keypad.status = "trigger"
    assert online.is_on is None
    assert online.available is False
    assert status.native_value == "trigger"
    assert status.available is True

    keypad.status = "ONLINE"
    assert online.is_on is True
    assert online.available is True
    keypad.status = "Offline"
    assert online.is_on is False
    assert online.available is True
    for unknown in ("", "   ", "breakDown", None, True, 0):
        keypad.status = unknown
        assert online.is_on is None
        assert online.available is False

    keypad.charge = "LowPower"
    assert low.is_on is None
    assert low.available is False
    assert charge.native_value == "LowPower"
    keypad.charge = "not-a-charge"
    assert low.is_on is None
    assert low.available is False
    assert charge.native_value == "not-a-charge"
    keypad.charge = "normal"
    assert low.is_on is False
    assert low.available is True
    keypad.charge = "lowPower"
    assert low.is_on is True
    assert low.available is True

    siren.status = "maybe"
    assert sounding.is_on is None
    assert sounding.available is False
    siren.status = "ON"
    assert sounding.is_on is True
    siren.status = "off"
    assert sounding.is_on is False
    assert sounding.available is True
    siren.charge = "lowPower"
    assert siren_low.is_on is True
    siren.charge = "standby"
    assert siren_low.is_on is None
    assert siren_low.available is False

    keypad.tamper_evident = "false"
    assert tamper.is_on is None
    assert tamper.available is False
    keypad.tamper_evident = False
    assert tamper.is_on is False
    assert tamper.available is True
    siren.main_power_supply = 0
    assert mains.is_on is None
    assert mains.available is False
    siren.main_power_supply = False
    assert mains.is_on is False
    assert mains.available is True


def test_blank_text_is_unavailable_without_dropping_real_strings() -> None:
    """Categorical sensors keep a non-blank string and reject blanks and other types."""
    extension = _extension()
    coordinator = _coordinator(extensions={0: extension})
    found = _diagnostics(coordinator)
    kind = found[f"{ENTRY}-extension-0-type"]
    status = found[f"{ENTRY}-extension-0-status"]
    assert kind.native_value == "wired"
    assert status.native_value == "offline"

    for invalid in (None, "", "   ", True, False, 0):
        extension.type = invalid
        extension.status = invalid
        assert kind.native_value is None
        assert kind.available is False
        assert status.native_value is None
        assert status.available is False

    extension.type = "wired"
    extension.status = "online"
    assert kind.native_value == "wired"
    assert status.native_value == "online"
    assert kind.available is True
    assert status.available is True


def test_failed_coordinator_marks_diagnostics_unavailable_and_recovers() -> None:
    """A failed refresh wins over a cached reading, then the next success restores it."""
    coordinator = _coordinator(
        keypads={0: _keypad()},
        sirens={0: _siren()},
        hub_batteries=[{"id": 0, "percent": 0, "status": "normal", "voltage": 0}],
        last_update_success=False,
    )
    found = _diagnostics(coordinator)
    watched = [
        _watch(found[f"{ENTRY}-keypad-0-temperature"]),
        _watch(found[f"{ENTRY}-keypad-0-tamper"]),
        _watch(found[f"{ENTRY}-siren-0-battery"]),
        _watch(found[f"{ENTRY}-hub-battery-0"]),
        _watch(found[f"{ENTRY}-hub-battery-voltage-0"]),
    ]
    for entity in watched:
        assert entity.available is False

    coordinator.last_update_success = True
    assert all(entity.available is True for entity in watched)
    for entity in watched:
        entity._handle_coordinator_update()
        assert entity.published[-1][1] is True

    coordinator.last_update_success = False
    assert all(entity.available is False for entity in watched)
    for entity in watched:
        entity._handle_coordinator_update()
        assert entity.published[-1][1] is False

    coordinator.last_update_success = True
    assert found[f"{ENTRY}-hub-battery-0"].native_value == 0
    assert found[f"{ENTRY}-keypad-0-tamper"].is_on is False
    assert coordinator.polls == []


def test_hub_battery_ids_skip_malformed_rows_and_keep_genuine_zero() -> None:
    """Missing, duplicate, and non-int ids do not raise or create extra entities."""
    rows: list[Any] = [
        "nope",
        None,
        {},
        {"percent": 90},
        {"id": None, "percent": 1},
        {"id": True, "percent": 2},
        {"id": False, "percent": 3},
        {"id": "0", "percent": 4},
        {"id": 1.5, "percent": 5},
        {"id": "bad"},
        {"id": 0, "percent": 0, "status": "normal", "voltage": 0},
        {"id": -1, "percent": 99},
        {"id": 3, "percent": 0},
        {"id": 3, "percent": 99},
        {"id": 2, "percent": 15},
    ]
    coordinator = _coordinator(hub_batteries=rows)
    sensors = loaded.sensor.build_host_sensors(coordinator, ENTRY)
    hub = [item for item in sensors if "hub-battery" in item.unique_id]
    assert [item.unique_id for item in hub] == [
        f"{ENTRY}-hub-battery-0",
        f"{ENTRY}-hub-battery-status-0",
        f"{ENTRY}-hub-battery-voltage-0",
        f"{ENTRY}-hub-battery-2",
    ]
    by_id = _by_unique_id(sensors)
    percent = _watch(by_id[f"{ENTRY}-hub-battery-0"])
    status = by_id[f"{ENTRY}-hub-battery-status-0"]
    voltage = by_id[f"{ENTRY}-hub-battery-voltage-0"]
    second = by_id[f"{ENTRY}-hub-battery-2"]
    assert percent.native_value == 0
    assert percent.available is True
    assert percent.name == "Hub battery"
    assert status.native_value == "normal"
    assert voltage.native_value == 0
    assert second.native_value == 15
    assert second.name == "Hub battery 2"
    assert f"{ENTRY}-hub-battery-status-2" not in by_id
    assert f"{ENTRY}-hub-battery-voltage-2" not in by_id

    for conflicting in ([{"id": 0, "percent": 50}] + rows, rows + [{"id": 0, "percent": 50}]):
        coordinator.hub_batteries = conflicting
        assert percent.available is status.available is voltage.available is False
        assert second.native_value == 15
    for broken in (None, {"id": 0}, "0", 0, [{"id": "0", "percent": 8}]):
        coordinator.hub_batteries = broken
        assert percent.native_value is None
        assert percent.available is False
        assert status.native_value is None
        assert voltage.native_value is None

    coordinator.hub_batteries = [{"id": 0, "percent": 40, "status": "", "voltage": True}]
    assert percent.native_value == 40
    assert percent.available is True
    assert status.native_value is None
    assert status.available is False
    assert voltage.native_value is None
    assert voltage.available is False
    percent._handle_coordinator_update()
    assert percent.published[-1] == (40, True)

    coordinator.hub_batteries = [{"id": 0, "percent": 0.0, "status": "full", "voltage": 12.5}]
    assert percent.native_value == 0.0
    assert status.native_value == "full"
    assert voltage.native_value == 12.5
    assert percent.available is True
    assert coordinator.polls == []


def test_hub_battery_without_optional_fields_does_not_invent_entities() -> None:
    """A bare id creates the percent sensor only, and a missing percent stays unknown."""
    coordinator = _coordinator(hub_batteries=[{"id": 0}, {"id": 1, "percent": 10, "status": False}])
    sensors = loaded.sensor.build_host_sensors(coordinator, ENTRY)
    hub_ids = [item.unique_id for item in sensors if "hub-battery" in item.unique_id]
    assert hub_ids == [
        f"{ENTRY}-hub-battery-0",
        f"{ENTRY}-hub-battery-1",
        f"{ENTRY}-hub-battery-status-1",
    ]
    by_id = _by_unique_id(sensors)
    assert by_id[f"{ENTRY}-hub-battery-0"].native_value is None
    assert by_id[f"{ENTRY}-hub-battery-0"].available is False
    assert by_id[f"{ENTRY}-hub-battery-1"].name == "Hub battery"
    assert by_id[f"{ENTRY}-hub-battery-1"].native_value == 10
    assert by_id[f"{ENTRY}-hub-battery-status-1"].available is False
    coordinator.hub_batteries = [{"id": 0, "percent": 0}]
    assert by_id[f"{ENTRY}-hub-battery-0"].native_value == 0
    assert by_id[f"{ENTRY}-hub-battery-0"].available is True


def test_absent_optional_peripheral_fields_are_not_registered() -> None:
    """Setup still omits a diagnostic whose source field was absent."""
    coordinator = _coordinator(
        keypads={0: _keypad(temperature=None, signal=None, isViaRepeater=None)},
        extensions={0: _extension(type=None, charge=None)},
    )
    found = _diagnostics(coordinator)
    assert f"{ENTRY}-keypad-0-temperature" not in found
    assert f"{ENTRY}-keypad-0-signal" not in found
    assert f"{ENTRY}-keypad-0-isviarepeater" not in found
    assert f"{ENTRY}-extension-0-type" not in found
    assert f"{ENTRY}-extension-0-charge" not in found
    assert f"{ENTRY}-extension-0-battery-low" not in found
    assert found[f"{ENTRY}-keypad-0-online"].is_on is True
    assert found[f"{ENTRY}-extension-0-online"].is_on is False


def test_remote_and_host_diagnostics_still_use_their_existing_readings() -> None:
    """Remote low-battery and the working host diagnostics stay on their own rules."""
    remote = model.Remote.from_dict({"id": 0, "name": "Hall fob", "charge": "normal"})
    coordinator = _coordinator(
        remotes={0: remote},
        host_status_node={"tamperEvident": False, "faultNum": 0, "ACConnect": False},
    )
    battery = peripheral.HikRemoteBattery(coordinator, ENTRY, 0)
    assert battery.is_on is False
    assert battery.available is True
    assert battery.unique_id == f"{ENTRY}-remote-0-battery-low"
    remote.charge = "lowPower"
    assert battery.is_on is True
    remote.charge = "LowPower"
    assert battery.is_on is None
    assert battery.available is False
    remote.charge = "normal"
    coordinator.last_update_success = False
    assert battery.available is False
    coordinator.last_update_success = True
    assert battery.available is True

    tamper = host["HikHostTamperBinary"](coordinator, ENTRY)
    fault = host["HikHostFaultCountSensor"](coordinator, ENTRY)
    ac = host["HikAcPowerBinary"](coordinator, ENTRY)
    assert tamper.is_on is False
    assert tamper.available is True
    assert fault.native_value == 0
    assert fault.available is True
    assert ac.is_on is False
    assert ac.available is True
    assert coordinator.polls == []


@pytest.mark.parametrize("invalid", [-1, 101, 255, float("inf"), True])
def test_bad_battery_percentages_recover(invalid):
    coordinator = _coordinator(
        keypads={0: _keypad()}, sirens={0: _siren()}, repeaters={0: _repeater()},
        hub_batteries=[{"id": 0, "percent": 0}],
    )
    entities = _diagnostics(coordinator)
    batteries = [entities[f"{ENTRY}-{suffix}"] for suffix in (
        "keypad-0-battery", "repeater-0-battery", "siren-0-battery", "hub-battery-0",
    )]
    for value, expected in ((invalid, None), (100, 100), (0, 0)):
        for group in (coordinator.keypads, coordinator.sirens, coordinator.repeaters):
            group[0].charge_value = value
        coordinator.hub_batteries[0]["percent"] = value
        for entity in batteries:
            assert entity.native_value == expected
            assert entity.available is (expected is not None)
