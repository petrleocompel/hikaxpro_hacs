"""Zone binary sensors: live reads, unknown values, and recovery.

Synthetic coordinator snapshots only. No panel, network, or alarm commands.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

import pytest

from .ha_platforms import load_platforms

loaded = load_platforms()
binary = loaded.binary
const = loaded.const
Status = binary.Status

_INVALID_BOOL = (None, "true", "false", 1, 0, "")
_ZONE_CLASSES = (
    "HikWirelessExtMagnetDetector",
    "HikMagneticContactDetector",
    "HikMagnetShockDetector",
    "HikMagnetOpenDetector",
    "HikMagnetTiltDetector",
    "HikMotionDetector",
    "HikTamperDetection",
    "HikBypassDetection",
    "HikArmedInfo",
    "HikAlarmInfo",
    "HikStayAwayInfo",
    "HikIsViaRepeaterInfo",
    "HikBinaryBatteryInfo",
)


def _write_attr(field: str) -> Callable[[Any, Any], None]:
    def write(zone: Any, value: Any) -> None:
        setattr(zone, field, value)

    return write


def _write_shock(field: str) -> Callable[[Any, Any], None]:
    def write(zone: Any, value: Any) -> None:
        nested = getattr(zone, "magnet_shock_current_status", None)
        if not isinstance(nested, SimpleNamespace):
            nested = SimpleNamespace()
            zone.magnet_shock_current_status = nested
        setattr(nested, field, value)

    return write


class _Spec:
    def __init__(
        self,
        spec_id: str,
        cls_name: str,
        key: str,
        entity_name: str,
        device_class: str,
        *,
        category: bool,
        icon: str | None,
        magnet: bool,
        raw_on: Any,
        raw_off: Any,
        invalid: tuple[Any, ...],
        write: Callable[[Any, Any], None],
    ) -> None:
        self.spec_id = spec_id
        self.cls_name = cls_name
        self.key = key
        self.entity_name = entity_name
        self.device_class = device_class
        self.category = category
        self.icon = icon
        self.magnet = magnet
        self.raw_on = raw_on
        self.raw_off = raw_off
        self.invalid = invalid
        self.write = write


def _spec(spec_id: str, cls_name: str, key: str, entity_name: str, device_class: str, **kwargs: Any) -> _Spec:
    return _Spec(spec_id, cls_name, key, entity_name, device_class, **kwargs)


_SPECS = (
    _spec(
        "wireless-magnet",
        "HikWirelessExtMagnetDetector",
        "magnet",
        "Magnet presence",
        "SAFETY",
        category=False,
        icon="mdi:magnet",
        magnet=True,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_attr("magnet_open_status"),
    ),
    _spec(
        "contact",
        "HikMagneticContactDetector",
        "magnet",
        "Magnet presence",
        "SAFETY",
        category=False,
        icon=None,
        magnet=True,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_attr("magnet_open_status"),
    ),
    _spec(
        "magnet-shock",
        "HikMagnetShockDetector",
        "magnet-shock",
        "Magnet shock detection",
        "SAFETY",
        category=False,
        icon=None,
        magnet=True,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_shock("magnet_shock_status"),
    ),
    _spec(
        "magnet-open",
        "HikMagnetOpenDetector",
        "magnet-open",
        "Magnet open detection",
        "SAFETY",
        category=False,
        icon=None,
        magnet=True,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_shock("magnet_open_status"),
    ),
    _spec(
        "magnet-tilt",
        "HikMagnetTiltDetector",
        "magnet-tilt",
        "Magnet tilt detection",
        "SAFETY",
        category=False,
        icon=None,
        magnet=True,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_shock("magnet_tilt_status"),
    ),
    _spec(
        "motion",
        "HikMotionDetector",
        "motion",
        "Motion",
        "MOTION",
        category=False,
        icon=None,
        magnet=False,
        raw_on=Status.TRIGGER,
        raw_off=Status.ONLINE,
        invalid=(None, "trigger", "online", 1, 0, True, False),
        write=_write_attr("status"),
    ),
    _spec(
        "tamper",
        "HikTamperDetection",
        "tamper",
        "Tamper",
        "TAMPER",
        category=True,
        icon="mdi:electric-switch",
        magnet=False,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_attr("tamper_evident"),
    ),
    _spec(
        "bypass",
        "HikBypassDetection",
        "bypass",
        "Bypass",
        "SAFETY",
        category=True,
        icon="mdi:alarm-light-off",
        magnet=False,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_attr("bypassed"),
    ),
    _spec(
        "armed",
        "HikArmedInfo",
        "armed",
        "Armed",
        "LOCK",
        category=True,
        icon="mdi:lock",
        magnet=False,
        raw_on=False,
        raw_off=True,
        invalid=_INVALID_BOOL,
        write=_write_attr("armed"),
    ),
    _spec(
        "alarm",
        "HikAlarmInfo",
        "alarm",
        "Alarm",
        "LOCK",
        category=True,
        icon="mdi:alarm-light",
        magnet=False,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_attr("alarm"),
    ),
    _spec(
        "stay-away",
        "HikStayAwayInfo",
        "stayaway",
        "Stay away",
        "LOCK",
        category=True,
        icon="mdi:shield-lock-outline",
        magnet=False,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_attr("stay_away"),
    ),
    _spec(
        "repeater",
        "HikIsViaRepeaterInfo",
        "isviarepeater",
        "Is via repeater",
        "CONNECTIVITY",
        category=True,
        icon="mdi:google-circles-extended",
        magnet=False,
        raw_on=True,
        raw_off=False,
        invalid=_INVALID_BOOL,
        write=_write_attr("is_via_repeater"),
    ),
    _spec(
        "battery",
        "HikBinaryBatteryInfo",
        "battery-low",
        "Battery low",
        "BATTERY",
        category=True,
        icon="mdi:battery",
        magnet=False,
        raw_on="lowPower",
        raw_off="normal",
        invalid=(None, "", "low", "charging", "LowPower", True, False, 0, 1),
        write=_write_attr("charge"),
    ),
)


def _coordinator(zones: Any, last_update_success: bool) -> SimpleNamespace:
    return SimpleNamespace(
        device_name="AX Hub",
        zones=zones,
        last_update_success=last_update_success,
    )


def _shell() -> SimpleNamespace:
    return SimpleNamespace(id=0, name="Office Door", model="0x00028", version="1.2.9")


def _entity(spec: _Spec, zone: Any, coordinator: SimpleNamespace) -> Any:
    cls = getattr(binary, spec.cls_name)
    entity = cls(coordinator, zone, "entry")
    entity.published = []
    entity.async_write_ha_state = lambda: entity.published.append(
        (entity.is_on, entity.available)
    )
    return entity


@pytest.mark.parametrize("spec", _SPECS, ids=[spec.spec_id for spec in _SPECS])
def test_zone_zero_false_is_a_state_and_metadata_stays(spec: _Spec) -> None:
    """Id 0 and a closed/off value are readable. Identity strings stay put."""
    zone = _shell()
    spec.write(zone, spec.raw_off)
    coordinator = _coordinator({0: zone, 5: _shell()}, last_update_success=True)
    entity = _entity(spec, zone, coordinator)

    assert entity.published == []
    assert entity.is_on is False
    assert entity.available is True
    assert entity._attr_unique_id == f"entry-{spec.key}-0"
    assert entity.entity_id == f"binary_sensor.ax_hub_{spec.key.replace('-', '_')}_0"
    assert entity.name == spec.entity_name
    assert entity._attr_has_entity_name is True
    assert entity._attr_device_class == getattr(binary.BinarySensorDeviceClass, spec.device_class)
    if spec.category:
        assert entity._attr_entity_category == binary.EntityCategory.DIAGNOSTIC
    else:
        assert getattr(entity, "_attr_entity_category", None) is None
    if spec.magnet:
        assert entity.icon == "mdi:magnet"
        assert entity._attr_icon == "mdi:magnet"
    elif spec.icon is not None:
        assert entity._attr_icon == spec.icon
    assert entity.device_info["identifiers"] == {(const.DOMAIN, "entry-0")}
    assert entity.device_info["name"] == "Office Door"
    assert entity.device_info["manufacturer"] == "HikVision"

    spec.write(zone, spec.raw_on)
    assert entity.is_on is True
    assert entity.available is True
    if spec.magnet:
        assert entity.icon == "mdi:magnet-on"
    elif spec.icon is not None:
        assert entity._attr_icon == spec.icon
    if spec.spec_id == "armed":
        assert zone.armed is False


@pytest.mark.parametrize("spec", _SPECS, ids=[spec.spec_id for spec in _SPECS])
def test_missing_zone_invalid_value_and_recovery(spec: _Spec) -> None:
    """Unknown stays unavailable, including id 0, then the same entity recovers."""
    zone = _shell()
    spec.write(zone, spec.raw_on)
    other = _shell()
    other.id = 5
    coordinator = _coordinator(None, last_update_success=False)
    entity = _entity(spec, zone, coordinator)

    assert entity.is_on is None
    assert entity.available is False

    coordinator.last_update_success = True
    for zones in (None, {}, {5: other}, [], ()):
        coordinator.zones = zones
        entity._handle_coordinator_update()
        assert entity.is_on is None
        assert entity.available is False
        assert entity.published[-1] == (None, False)

    bare = _shell()
    coordinator.zones = {0: bare}
    assert entity.is_on is None
    assert entity.available is False

    for value in spec.invalid:
        spec.write(zone, value)
        coordinator.zones = {0: zone}
        assert entity.is_on is None
        assert entity.available is False

    spec.write(zone, spec.raw_off)
    coordinator.zones = {0: zone}
    assert entity.is_on is False
    assert entity.available is True
    entity._handle_coordinator_update()
    assert entity.published[-1] == (False, True)

    coordinator.last_update_success = False
    assert entity.is_on is False
    assert entity.available is False
    entity._handle_coordinator_update()
    assert entity.published[-1] == (False, False)

    coordinator.zones = {}
    coordinator.last_update_success = True
    assert entity.is_on is None
    assert entity.available is False

    replacement = _shell()
    replacement.name = "Replaced"
    replacement.model = None
    spec.write(replacement, spec.raw_on)
    coordinator.zones = {0: replacement}
    assert entity.is_on is True
    assert entity.available is True
    assert entity.device_info["name"] == "Office Door"
    assert entity.device_info["manufacturer"] == "HikVision"
    assert entity.device_info["identifiers"] == {(const.DOMAIN, "entry-0")}
    entity._handle_coordinator_update()
    assert entity.published[-1] == (True, True)
    if spec.magnet:
        assert entity.icon == "mdi:magnet-on"


@pytest.mark.parametrize("status", [item for item in Status if item is not Status.TRIGGER])
def test_known_non_trigger_motion_status_is_off(status: Status) -> None:
    zone = _shell()
    zone.status = status
    entity = binary.HikMotionDetector(_coordinator({0: zone}, True), zone, "entry")
    assert entity.is_on is False
    assert entity.available is True


def test_parsed_zone_zero_and_snapshot_replacement() -> None:
    """Real model objects, zone id 0, and a later snapshot with the opposite flags."""
    first = binary.Zone.from_dict(
        {
            "id": 0,
            "name": "Office Door",
            "model": "0x00028",
            "version": "1.2.9",
            "status": "online",
            "armed": True,
            "alarm": False,
            "bypassed": False,
            "tamperEvident": False,
            "stayAway": False,
            "isViaRepeater": False,
            "magnetOpenStatus": False,
            "charge": "normal",
            "MagnetShockCurrentStatus": {
                "magnetOpenStatus": False,
                "magnetShockStatus": False,
                "magnetTiltStatus": False,
            },
        }
    )
    coordinator = _coordinator({0: first}, True)
    entities = {
        name: getattr(binary, name)(coordinator, first, "entry") for name in _ZONE_CLASSES
    }

    assert entities["HikWirelessExtMagnetDetector"].is_on is False
    assert entities["HikMagneticContactDetector"].is_on is False
    assert entities["HikMagnetShockDetector"].is_on is False
    assert entities["HikMagnetOpenDetector"].is_on is False
    assert entities["HikMagnetTiltDetector"].is_on is False
    assert entities["HikMotionDetector"].is_on is False
    assert entities["HikTamperDetection"].is_on is False
    assert entities["HikBypassDetection"].is_on is False
    assert entities["HikArmedInfo"].is_on is False
    assert first.armed is True
    assert entities["HikAlarmInfo"].is_on is False
    assert entities["HikStayAwayInfo"].is_on is False
    assert entities["HikIsViaRepeaterInfo"].is_on is False
    assert entities["HikBinaryBatteryInfo"].is_on is False
    assert all(entity.available is True for entity in entities.values())

    second = binary.Zone.from_dict(
        {
            "id": 0,
            "name": "Replaced",
            "status": "trigger",
            "armed": False,
            "alarm": True,
            "bypassed": True,
            "tamperEvident": True,
            "stayAway": True,
            "isViaRepeater": True,
            "magnetOpenStatus": True,
            "charge": "lowPower",
            "MagnetShockCurrentStatus": {
                "magnetOpenStatus": True,
                "magnetShockStatus": True,
                "magnetTiltStatus": True,
            },
        }
    )
    coordinator.zones = {0: second}
    assert all(entity.is_on is True for entity in entities.values())
    assert all(entity.available is True for entity in entities.values())
    assert all(entity.device_info["name"] == "Office Door" for entity in entities.values())
    assert first.armed is True
    assert second.armed is False


def test_contact_and_nested_magnet_fields_stay_independent() -> None:
    """Top-level magnet open is not the nested shock open flag."""
    zone = _shell()
    zone.magnet_open_status = False
    zone.magnet_shock_current_status = SimpleNamespace(
        magnet_open_status=True,
        magnet_shock_status=None,
        magnet_tilt_status=False,
    )
    coordinator = _coordinator({0: zone}, True)
    contact = binary.HikMagneticContactDetector(coordinator, zone, "entry")
    external = binary.HikWirelessExtMagnetDetector(coordinator, zone, "entry")
    opened = binary.HikMagnetOpenDetector(coordinator, zone, "entry")
    shock = binary.HikMagnetShockDetector(coordinator, zone, "entry")
    tilt = binary.HikMagnetTiltDetector(coordinator, zone, "entry")

    assert contact.is_on is False and contact.available is True
    assert external.is_on is False and external.available is True
    assert contact.icon == "mdi:magnet"
    assert opened.is_on is True and opened.available is True
    assert opened.icon == "mdi:magnet-on"
    assert shock.is_on is None and shock.available is False
    assert shock.icon == "mdi:help"
    assert tilt.is_on is False and tilt.available is True

    zone.magnet_open_status = None
    zone.magnet_shock_current_status = None
    assert contact.is_on is None and contact.available is False
    assert opened.is_on is None and opened.available is False
    assert shock.is_on is None and shock.available is False
    assert tilt.is_on is None and tilt.available is False


def test_rejected_motion_status_from_the_parser_is_unknown() -> None:
    zone = binary.Zone.from_dict(
        {"id": 0, "name": "Hall", "armed": False, "status": "not-a-status"}
    )
    assert zone.status is None
    entity = binary.HikMotionDetector(_coordinator({0: zone}, True), zone, "entry")
    assert entity.is_on is None
    assert entity.available is False


def test_zone_classes_use_the_inherited_coordinator_update() -> None:
    inherited = binary.CoordinatorEntity._handle_coordinator_update
    for name in _ZONE_CLASSES:
        assert getattr(binary, name)._handle_coordinator_update is inherited
