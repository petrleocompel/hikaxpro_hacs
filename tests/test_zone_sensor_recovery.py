"""Zone sensor snapshot reads, validation, and recovery for all six sensor types.

Synthetic coordinator snapshots only. No panel, network, or alarm commands.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from .ha_platforms import load_platforms

loaded = load_platforms()
sensor = loaded.sensor
model = loaded.model
const = loaded.const

ALL_SENSOR_SPECS = (
    ("temperature", sensor.HikTemperature, "temp", "temperature", "Temperature", "mdi:thermometer", 22, 0),
    ("humidity", sensor.HikHumidity, "humid", "humidity", "Humidity", "mdi:cloud-percent", 55, 0),
    ("charge_value", sensor.HikBatteryInfo, "battery", "battery", "Battery", "mdi:battery", 80, 0),
    ("charge", sensor.HikChargeStatus, "charge", "charge", "Charge status", "mdi:battery-heart-variant", "normal", "lowPower"),
    ("signal", sensor.HikSignalInfo, "signal", "signal", "Signal", "mdi:signal", 95, 0),
    ("status", sensor.HikStatusInfo, "status", "status", "Status", "mdi:access-point-check", "online", "trigger"),
)

NUMERIC_CLASSES = (
    ("temperature", sensor.HikTemperature),
    ("humidity", sensor.HikHumidity),
    ("charge_value", sensor.HikBatteryInfo),
    ("signal", sensor.HikSignalInfo),
)


def _zone(zone_id: int = 0, **overrides: Any) -> Any:
    payload: dict[str, Any] = {
        "id": zone_id,
        "name": "Hall Detector",
        "status": "online",
        "armed": False,
        "temperature": 22,
        "humidity": 55,
        "chargeValue": 80,
        "charge": "normal",
        "signal": 95,
        "model": "0x00026",
        "version": "V1.0.0",
    }
    payload.update(overrides)
    return model.Zone.from_dict(payload)


def _coordinator(
    zones: dict[int, Any] | None,
    *,
    last_update_success: bool = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        device_name="AX Hub",
        zones=zones,
        last_update_success=last_update_success,
    )


def _entity(cls: type, coordinator: SimpleNamespace, zone: Any, entry_id: str = "entry") -> Any:
    entity = cls(coordinator, zone, entry_id)
    entity.published = []
    entity.async_write_ha_state = lambda: entity.published.append(
        (entity.native_value, entity.available)
    )
    return entity


def test_metadata_ids_and_device_links_preserved() -> None:
    """Public classes keep their unique_id, entity_id, metadata, and device_info."""
    zone = _zone(0)
    coordinator = _coordinator({0: zone})

    expected_device = {(const.DOMAIN, "entry-0")}
    for _, cls, unique_key, entity_key, name, icon, initial, _ in ALL_SENSOR_SPECS:
        entity = _entity(cls, coordinator, zone)
        assert entity.unique_id == f"entry-{unique_key}-0"
        assert entity.entity_id == f"sensor.ax_hub_{entity_key}_0"
        assert entity.name == name
        assert entity._attr_has_entity_name is True
        actual_icon = entity.icon if hasattr(entity, "icon") else entity._attr_icon
        assert actual_icon == icon
        assert entity.native_value == initial
        assert entity.available is True
        assert entity.device_info["identifiers"] == expected_device
        assert entity.device_info["manufacturer"] == "HikVision"
        assert entity.device_info["name"] == "Hall Detector"
        assert entity.device_info["sw_version"] == "V1.0.0"

    temp = _entity(sensor.HikTemperature, coordinator, zone)
    assert temp._attr_device_class == sensor.SensorDeviceClass.TEMPERATURE
    assert temp._attr_native_unit_of_measurement == sensor.UnitOfTemperature.CELSIUS
    assert temp._attr_state_class == sensor.SensorStateClass.MEASUREMENT
    assert temp.entity_category is None

    humid = _entity(sensor.HikHumidity, coordinator, zone)
    assert humid._attr_device_class == sensor.SensorDeviceClass.HUMIDITY
    assert humid._attr_native_unit_of_measurement == sensor.PERCENTAGE
    assert humid._attr_state_class == sensor.SensorStateClass.MEASUREMENT
    assert humid.entity_category is None

    battery = _entity(sensor.HikBatteryInfo, coordinator, zone)
    assert battery._attr_device_class == sensor.SensorDeviceClass.BATTERY
    assert battery._attr_native_unit_of_measurement == sensor.PERCENTAGE
    assert battery._attr_state_class == sensor.SensorStateClass.MEASUREMENT
    assert battery.entity_category == sensor.EntityCategory.DIAGNOSTIC

    charge = _entity(sensor.HikChargeStatus, coordinator, zone)
    assert charge.entity_category == sensor.EntityCategory.DIAGNOSTIC
    assert not hasattr(charge, "_attr_device_class")
    assert not hasattr(charge, "_attr_state_class")

    sig = _entity(sensor.HikSignalInfo, coordinator, zone)
    assert sig._attr_device_class == sensor.SensorDeviceClass.SIGNAL_STRENGTH
    assert sig._attr_native_unit_of_measurement == sensor.SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    assert sig._attr_state_class == sensor.SensorStateClass.MEASUREMENT
    assert sig.entity_category == sensor.EntityCategory.DIAGNOSTIC

    status = _entity(sensor.HikStatusInfo, coordinator, zone)
    assert status.entity_category is None


@pytest.mark.parametrize("field,cls,unique_key,entity_key,name,icon,fresh_val,alt_val", ALL_SENSOR_SPECS)
def test_initial_and_subsequent_values_use_current_snapshot(
    field: str,
    cls: type,
    unique_key: str,
    entity_key: str,
    name: str,
    icon: str,
    fresh_val: Any,
    alt_val: Any,
) -> None:
    """Entities read coordinator.zones rather than stale initial zone data."""
    stale = _zone(
        0,
        temperature=11,
        humidity=21,
        chargeValue=31,
        charge="staleCharge",
        signal=41,
        status="offline",
    )
    fresh = _zone(0)
    coordinator = _coordinator({0: fresh})
    entity = _entity(cls, coordinator, stale)

    assert entity.native_value == fresh_val
    assert entity.available is True

    updated = _zone(
        0,
        temperature=0,
        humidity=0,
        chargeValue=0,
        charge="lowPower",
        signal=0,
        status="trigger",
    )
    coordinator.zones = {0: updated}
    assert entity.native_value == alt_val
    assert entity.available is True
    entity._handle_coordinator_update()
    assert entity.published[-1] == (alt_val, True)


@pytest.mark.parametrize("field,cls,unique_key,entity_key,name,icon,fresh_val,_alt", ALL_SENSOR_SPECS)
def test_missing_zone_and_missing_field_avoid_keyerror_and_recover(
    field: str,
    cls: type,
    unique_key: str,
    entity_key: str,
    name: str,
    icon: str,
    fresh_val: Any,
    _alt: Any,
) -> None:
    """Missing zones or fields yield None/unavailable at init and on updates, then recover."""
    zone = _zone(0)
    other = _zone(5)

    for initial_zones in (None, {}, {5: other}):
        coord_init = _coordinator(initial_zones)
        entity_init = _entity(cls, coord_init, zone)
        assert entity_init.native_value is None
        assert entity_init.available is False

    coordinator = _coordinator({0: zone})
    entity = _entity(cls, coordinator, zone)
    assert entity.native_value == fresh_val
    assert entity.available is True

    for bad_zones in (
        None,
        {},
        {5: other},
        {0: None},
        {0: SimpleNamespace(id=0)},
        {0: SimpleNamespace(id=0, **{field: None})},
    ):
        coordinator.zones = bad_zones
        assert entity.native_value is None
        assert entity.available is False
        entity._handle_coordinator_update()
        assert entity.published[-1] == (None, False)

    coordinator.zones = {0: zone}
    assert entity.native_value == fresh_val
    assert entity.available is True
    entity._handle_coordinator_update()
    assert entity.published[-1] == (fresh_val, True)


@pytest.mark.parametrize("field,cls", NUMERIC_CLASSES)
def test_numeric_zero_valid_and_bool_or_nonfinite_rejected(field: str, cls: type) -> None:
    """0 and finite floats/ints are valid; booleans, NaN, Inf, and strings are rejected."""
    base = _zone(0)
    coordinator = _coordinator({0: base})
    entity = _entity(cls, coordinator, base)

    for valid in (0, 0.0, -5, 42.5, 100, 101):
        if field in ("humidity", "charge_value") and not 0 <= valid <= 100:
            coordinator.zones = {0: SimpleNamespace(id=0, **{field: valid})}
            assert entity.native_value is None
            assert entity.available is False
            continue
        coordinator.zones = {0: SimpleNamespace(id=0, **{field: valid})}
        assert entity.native_value == valid
        assert entity.available is True

    for invalid in (True, False, float("nan"), float("inf"), float("-inf"), "0", "22", None):
        coordinator.zones = {0: SimpleNamespace(id=0, **{field: invalid})}
        assert entity.native_value is None
        assert entity.available is False

    coordinator.zones = {0: base}
    entity._handle_coordinator_update()
    assert entity.available is True


def test_charge_rejects_non_string_and_blank_values() -> None:
    """Charge status accepts non-empty strings and rejects booleans, numbers, and blanks."""
    base = _zone(0, charge="normal")
    coordinator = _coordinator({0: base})
    entity = _entity(sensor.HikChargeStatus, coordinator, base)

    for valid in ("normal", "lowPower"):
        coordinator.zones = {0: SimpleNamespace(id=0, charge=valid)}
        assert entity.native_value == valid
        assert entity.available is True

    for invalid in (None, "", "   ", True, False, 0, 1, float("nan")):
        coordinator.zones = {0: SimpleNamespace(id=0, charge=invalid)}
        assert entity.native_value is None
        assert entity.available is False

    coordinator.zones = {0: base}
    assert entity.native_value == "normal"
    assert entity.available is True


def test_status_validates_against_model_enum_and_maps_icons() -> None:
    """Status sensor validates against model.Status, handles all enum members, and maps icons."""
    base = _zone(0, status="online")
    coordinator = _coordinator({0: base})
    entity = _entity(sensor.HikStatusInfo, coordinator, base)

    expected_icons = {
        model.Status.OFFLINE: "mdi:signal-off",
        model.Status.NOT_RELATED: "mdi:help",
        model.Status.ONLINE: "mdi:access-point-check",
        model.Status.TRIGGER: "mdi:alarm-light",
        model.Status.BREAK_DOWN: "mdi:image-broken-variant",
        model.Status.HEART_BEAT_ABNORMAL: "mdi:heart-broken",
    }

    for status_member, expected_icon in expected_icons.items():
        coordinator.zones = {0: SimpleNamespace(id=0, status=status_member)}
        assert entity.native_value == status_member.value
        assert entity.available is True
        assert entity.icon == expected_icon

        coordinator.zones = {0: SimpleNamespace(id=0, status=status_member.value)}
        assert entity.native_value == status_member.value
        assert entity.available is True
        assert entity.icon == expected_icon

    for invalid in (
        None,
        "",
        "   ",
        "unknown",
        "ONLINE",
        True,
        False,
        0,
        1,
        float("nan"),
        model.DetectorType.PIR_DETECTOR,
    ):
        coordinator.zones = {0: SimpleNamespace(id=0, status=invalid)}
        assert entity.native_value is None
        assert entity.available is False
        assert entity.icon is None

    coordinator.zones = {0: base}
    entity._handle_coordinator_update()
    assert entity.native_value == "online"
    assert entity.available is True
    assert entity.icon == "mdi:access-point-check"


@pytest.mark.parametrize("field,cls,unique_key,entity_key,name,icon,fresh_val,_alt", ALL_SENSOR_SPECS)
def test_failed_coordinator_marks_entity_unavailable_and_recovers(
    field: str,
    cls: type,
    unique_key: str,
    entity_key: str,
    name: str,
    icon: str,
    fresh_val: Any,
    _alt: Any,
) -> None:
    """Failed coordinator marks every zone sensor unavailable even with cached data."""
    zone = _zone(0)
    coordinator = _coordinator({0: zone}, last_update_success=False)
    entity = _entity(cls, coordinator, zone)

    assert entity.available is False

    coordinator.last_update_success = True
    assert entity.available is True
    assert entity.native_value == fresh_val
    entity._handle_coordinator_update()
    assert entity.published[-1] == (fresh_val, True)

    coordinator.last_update_success = False
    assert entity.available is False
    entity._handle_coordinator_update()
    assert entity.published[-1][1] is False

    coordinator.last_update_success = True
    assert entity.available is True
    entity._handle_coordinator_update()
    assert entity.published[-1] == (fresh_val, True)


def test_malformed_optional_measurements_leave_other_zone_data_usable() -> None:
    zone = _zone(armed=0, charge={}, chargeValue=True, temperature="bad", humidity=0, signal=0)
    assert zone.armed is None
    assert zone.charge is None and zone.charge_value is None
    assert zone.temperature is None
    assert zone.humidity == zone.signal == 0
    assert zone.status is model.Status.ONLINE
    assert model.Zone.from_dict({"id": 0}).armed is None
