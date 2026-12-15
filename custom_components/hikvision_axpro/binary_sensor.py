"""Binary Sensors.

Hikvision binary sensors.
"""

from __future__ import annotations

import logging

from homeassistant.components.binary_sensor import (
    DOMAIN as SENSOR_DOMAIN,
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HikAxProDataUpdateCoordinator
from .const import DATA_COORDINATOR, DOMAIN
from .diagnostic_values import binary_reading, strict_bool
from .entity_discovery import track_diagnostics, track_zone_entities
from .entity_id import build_entity_id
from .hik_device import HikDevice
from .model import (
    MOTION_DETECTOR_TYPES,
    AccessModuleType,
    DetectorType,
    Status,
    Zone,
    ZoneAttrib,
    ZoneConfig,
)
from .host_entities import build_host_binary_sensors
from .peripheral_entities import (
    build_peripheral_binary_sensors,
    register_peripheral_devices,
)
from .siren_entities import (
    build_siren_binary_sensors,
    register_siren_devices,
)

_LOGGER = logging.getLogger(__name__)


def _zone_entities(
    zone: Zone,
    detector: DetectorType | None,
    config: ZoneConfig | None = None,
):
    """Contact variants share one registry key for the same zone."""
    if zone.magnet_open_status is not None:
        if detector == DetectorType.WIRELESS_EXTERNAL_MAGNET_DETECTOR:
            yield "magnet", HikWirelessExtMagnetDetector
        elif detector in (DetectorType.DOOR_MAGNETIC_CONTACT_DETECTOR, DetectorType.SLIM_MAGNETIC_CONTACT):
            yield "magnet", HikMagneticContactDetector
    shock = zone.magnet_shock_current_status
    if detector == DetectorType.MAGNET_SHOCK_DETECTOR and shock is not None:
        if shock.magnet_tilt_status is not None:
            yield "magnet-tilt", HikMagnetTiltDetector
        if shock.magnet_open_status is not None:
            yield "magnet-open", HikMagnetOpenDetector
        if shock.magnet_shock_status is not None:
            yield "magnet-shock", HikMagnetShockDetector
    if detector in MOTION_DETECTOR_TYPES and zone.status is not None:
        yield "motion", HikMotionDetector
    if (
        detector is DetectorType.OTHER
        and _is_local_wired_activity_zone(zone, config)
        and isinstance(zone.status, Status)
    ):
        yield "activity", HikZoneActivity
    if zone.tamper_evident is not None:
        yield "tamper", HikTamperDetection
    if zone.bypassed is not None:
        yield "bypass", HikBypassDetection
    if zone.armed is not None:
        yield "armed", HikArmedInfo
    if zone.alarm is not None:
        yield "alarm", HikAlarmInfo
    if zone.stay_away is not None:
        yield "stayaway", HikStayAwayInfo
    if zone.is_via_repeater is not None:
        yield "isviarepeater", HikIsViaRepeaterInfo
    if zone.charge is not None:
        yield "battery-low", HikBinaryBatteryInfo


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Use the snapshot already fetched by coordinator.init_device()."""

    coordinator: HikAxProDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id][
        DATA_COORDINATOR
    ]
    device_registry = dr.async_get(hass)
    register_siren_devices(device_registry, coordinator, entry.entry_id)
    register_peripheral_devices(device_registry, coordinator, entry.entry_id)
    devices = track_diagnostics(
        coordinator, entry, async_add_entities,
        build_siren_binary_sensors, build_peripheral_binary_sensors, build_host_binary_sensors,
    )
    devices.extend(
        track_zone_entities(
            coordinator,
            entry,
            device_registry,
            async_add_entities,
            lambda zone, detector: _zone_entities(
                zone, detector, _zone_config(coordinator, zone.id)
            ),
        )
    )
    _LOGGER.debug("Setting up %s binary sensors", len(devices))
    async_add_entities(devices, False)


def _zone_record(coordinator, zone_id: int):
    """Current zone snapshot. Id 0 is a real zone; a missing map is absent."""
    zones = getattr(coordinator, "zones", None)
    if isinstance(zones, dict):
        return zones.get(zone_id)
    return None


def _zone_config(coordinator, zone_id: int):
    """Current zone configuration snapshot. Id 0 is a real zone; a missing map is absent."""
    devices = getattr(coordinator, "devices", None)
    if isinstance(devices, dict):
        return devices.get(zone_id)
    return None


def _confirmed_enum(zone_value: object, config_value: object, expected: object) -> bool:
    """Confirm one parsed enum from zone and/or config with no conflicting value."""
    if config_value is not None and config_value is not expected:
        return False
    if zone_value is not None and zone_value is not expected:
        return False
    return config_value is expected or zone_value is expected


def _is_local_wired_activity_zone(zone, config) -> bool:
    """True only for a confirmed localTransmitter + other zone with no conflicts."""
    if zone is None or any(
        getattr(source, "invalid_zone_mapping", False) for source in (zone, config)
    ):
        return False
    zone_detector = getattr(zone, "detector_type", None)
    config_detector = getattr(config, "detector_type", None)
    if not getattr(config, "detector_type_reported", True):
        config_detector = None
    if not _confirmed_enum(zone_detector, config_detector, DetectorType.OTHER):
        return False
    zone_module = getattr(zone, "access_module_type", None)
    config_module = getattr(config, "access_module_type", None)
    if not _confirmed_enum(
        zone_module, config_module, AccessModuleType.LOCAL_TRANSMITTER
    ):
        return False
    zone_attrib = getattr(zone, "zone_attrib", None)
    config_attrib = getattr(config, "zone_attrib", None)
    if config_attrib is not None and config_attrib is not ZoneAttrib.WIRED:
        return False
    if zone_attrib is not None and zone_attrib is not ZoneAttrib.WIRED:
        return False
    return True


def _wired_activity_on(zone, config) -> bool | None:
    """Trigger is on, online is off; any other status or unconfirmed zone is unknown."""
    if not _is_local_wired_activity_zone(zone, config):
        return None
    status = getattr(zone, "status", None)
    if status is Status.TRIGGER:
        return True
    if status is Status.ONLINE:
        return False
    return None


def _zone_flag(zone, field: str) -> bool | None:
    if zone is None:
        return None
    return strict_bool(getattr(zone, field, None))


def _shock_flag(zone, field: str) -> bool | None:
    """One nested magnet/shock field. A sibling flag does not fill it in."""
    if zone is None:
        return None
    nested = getattr(zone, "magnet_shock_current_status", None)
    if nested is None:
        return None
    return strict_bool(getattr(nested, field, None))


def _motion_on(zone) -> bool | None:
    """Trigger is on. Any other parsed Status is off. Anything else is unknown."""
    if zone is None:
        return None
    status = getattr(zone, "status", None)
    if not isinstance(status, Status):
        return None
    return status is Status.TRIGGER


def _battery_low(zone) -> bool | None:
    return binary_reading("battery-low", getattr(zone, "charge", None))


def _armed_unlocked(zone) -> bool | None:
    """Lock class: armed is Locked (off), disarmed is Unlocked (on)."""
    armed = _zone_flag(zone, "armed")
    if armed is None:
        return None
    return not armed


def _magnet_icon(is_on: bool | None) -> str:
    if is_on is True:
        return "mdi:magnet-on"
    if is_on is False:
        return "mdi:magnet"
    return "mdi:help"


class _HikZoneBinary(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Live zone flag from the coordinator snapshot.

    A missing zone, a missing optional field, or an invalid value leaves
    ``is_on`` unknown and the public entity unavailable. A failed refresh
    also marks the entity unavailable, even if the previous snapshot remains.
    The inherited coordinator update only writes HA state.
    """

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self,
        coordinator: HikAxProDataUpdateCoordinator,
        zone: Zone,
        entry_id: str,
        *,
        key: str,
        device_class: BinarySensorDeviceClass | None = None,
        icon: str | None = None,
        diagnostic: bool = False,
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{entry_id}-{key}-{zone.id}"
        self._attr_device_class = device_class
        self._attr_has_entity_name = True
        if icon is not None:
            self._attr_icon = icon
        if diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, key, zone.id
        )

    def _current_zone(self):
        return _zone_record(self.coordinator, self.zone.id)

    def _value(self, zone) -> bool | None:
        raise NotImplementedError

    @property
    def is_on(self) -> bool | None:
        """Return the current flag, or None when it cannot be read."""
        return self._value(self._current_zone())

    @property
    def available(self) -> bool:
        """False when the last update failed or the current value is unknown."""
        return super().available and self.is_on is not None


class _MagnetIcons:
    """Magnet glyph follows the live flag, including before the first push."""

    @property
    def icon(self) -> str:
        chosen = _magnet_icon(self.is_on)
        self._attr_icon = chosen
        return chosen


class _HikMagnetPresence(_MagnetIcons, _HikZoneBinary):
    """Top-level magnet open flag. The nested shock copy is a different sensor."""

    @property
    def name(self) -> str | None:
        return "Magnet presence"

    def _value(self, zone) -> bool | None:
        return _zone_flag(zone, "magnet_open_status")


class HikWirelessExtMagnetDetector(_HikMagnetPresence):
    """Representation of Hikvision external magnet detector."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="magnet",
            device_class=BinarySensorDeviceClass.SAFETY,
            icon="mdi:magnet",
        )


class HikMagneticContactDetector(_HikMagnetPresence):
    """Representation of Hikvision external magnet detector."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="magnet",
            device_class=BinarySensorDeviceClass.SAFETY,
        )


class HikMagnetShockDetector(_MagnetIcons, _HikZoneBinary):
    """Representation of Hikvision external magnet detector."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="magnet-shock",
            device_class=BinarySensorDeviceClass.SAFETY,
        )

    @property
    def name(self) -> str | None:
        return "Magnet shock detection"

    def _value(self, zone) -> bool | None:
        return _shock_flag(zone, "magnet_shock_status")


class HikMagnetOpenDetector(_MagnetIcons, _HikZoneBinary):
    """Representation of Hikvision external magnet detector."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="magnet-open",
            device_class=BinarySensorDeviceClass.SAFETY,
        )

    @property
    def name(self) -> str | None:
        return "Magnet open detection"

    def _value(self, zone) -> bool | None:
        return _shock_flag(zone, "magnet_open_status")


class HikMagnetTiltDetector(_MagnetIcons, _HikZoneBinary):
    """Representation of Hikvision external magnet detector."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="magnet-tilt",
            device_class=BinarySensorDeviceClass.SAFETY,
        )

    @property
    def name(self) -> str | None:
        return "Magnet tilt detection"

    def _value(self, zone) -> bool | None:
        return _shock_flag(zone, "magnet_tilt_status")


class HikMotionDetector(_HikZoneBinary):
    """Representation of Hikvision PIR / motion detector."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="motion",
            device_class=BinarySensorDeviceClass.MOTION,
        )

    @property
    def name(self) -> str | None:
        return "Motion"

    def _value(self, zone) -> bool | None:
        return _motion_on(zone)


class HikZoneActivity(_HikZoneBinary):
    """Generic activity binary sensor for confirmed local wired zones."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="activity",
            device_class=None,
        )

    @property
    def name(self) -> str | None:
        return "Activity"

    def _value(self, zone) -> bool | None:
        return _wired_activity_on(zone, _zone_config(self.coordinator, self.zone.id))


class HikTamperDetection(_HikZoneBinary):
    """Representation of Hikvision tamper detection."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="tamper",
            device_class=BinarySensorDeviceClass.TAMPER,
            icon="mdi:electric-switch",
            diagnostic=True,
        )

    @property
    def name(self) -> str | None:
        return "Tamper"

    def _value(self, zone) -> bool | None:
        return _zone_flag(zone, "tamper_evident")


class HikBypassDetection(_HikZoneBinary):
    """Representation of Hikvision bypass detection."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="bypass",
            device_class=BinarySensorDeviceClass.SAFETY,
            icon="mdi:alarm-light-off",
            diagnostic=True,
        )

    @property
    def name(self) -> str | None:
        return "Bypass"

    def _value(self, zone) -> bool | None:
        return _zone_flag(zone, "bypassed")


class HikArmedInfo(_HikZoneBinary):
    """Zone armed diagnostic.

    Device class lock shows on as Unlocked and off as Locked. zone.armed stays
    the panel flag; is_on is its inverse. A missing zone or a non-boolean
    armed flag is unknown, and the entity is unavailable.
    """

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="armed",
            device_class=BinarySensorDeviceClass.LOCK,
            icon="mdi:lock",
            diagnostic=True,
        )

    @property
    def name(self) -> str | None:
        return "Armed"

    @property
    def is_on(self) -> bool | None:
        """Return False when armed (Locked) and True when disarmed (Unlocked)."""
        return super().is_on

    @property
    def available(self) -> bool:
        """False until a successful refresh has a boolean armed flag."""
        return super().available

    def _value(self, zone) -> bool | None:
        return _armed_unlocked(zone)


class HikAlarmInfo(_HikZoneBinary):
    """Representation of Hikvision alarm status."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="alarm",
            device_class=BinarySensorDeviceClass.LOCK,
            icon="mdi:alarm-light",
            diagnostic=True,
        )

    @property
    def name(self) -> str | None:
        return "Alarm"

    def _value(self, zone) -> bool | None:
        return _zone_flag(zone, "alarm")


class HikStayAwayInfo(_HikZoneBinary):
    """Representation of Hikvision Stay away status."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="stayaway",
            device_class=BinarySensorDeviceClass.LOCK,
            icon="mdi:shield-lock-outline",
            diagnostic=True,
        )

    @property
    def name(self) -> str | None:
        return "Stay away"

    def _value(self, zone) -> bool | None:
        return _zone_flag(zone, "stay_away")


class HikIsViaRepeaterInfo(_HikZoneBinary):
    """Representation of Hikvision is via repeater status."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="isviarepeater",
            device_class=BinarySensorDeviceClass.CONNECTIVITY,
            icon="mdi:google-circles-extended",
            diagnostic=True,
        )

    @property
    def name(self) -> str | None:
        return "Is via repeater"

    def _value(self, zone) -> bool | None:
        return _zone_flag(zone, "is_via_repeater")


class HikBinaryBatteryInfo(_HikZoneBinary):
    """Representation of Hikvision binary battery info."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(
            coordinator,
            zone,
            entry_id,
            key="battery-low",
            device_class=BinarySensorDeviceClass.BATTERY,
            icon="mdi:battery",
            diagnostic=True,
        )

    @property
    def name(self) -> str | None:
        return "Battery low"

    def _value(self, zone) -> bool | None:
        return _battery_low(zone)
