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
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HikAxProDataUpdateCoordinator
from .const import DATA_COORDINATOR, DOMAIN
from .hik_device import HikDevice
from .entity_id import build_entity_id
from .model import (
    MOTION_DETECTOR_TYPES,
    DetectorType,
    Status,
    Zone,
    zone_device_model,
)
from .host_entities import build_host_binary_sensors
from .peripheral_entities import (
    HikRemoteBattery,
    build_peripheral_binary_sensors,
    register_peripheral_devices,
)
from .siren_entities import (
    build_siren_binary_sensors,
    register_siren_devices,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a Hikvision ax pro alarm control panel based on a config entry."""

    coordinator: HikAxProDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id][
        DATA_COORDINATOR
    ]
    devices = []
    await coordinator.async_request_refresh()
    device_registry = dr.async_get(hass)
    register_siren_devices(device_registry, coordinator, entry.entry_id)
    register_peripheral_devices(device_registry, coordinator, entry.entry_id)
    devices.extend(build_siren_binary_sensors(coordinator, entry.entry_id))
    devices.extend(build_peripheral_binary_sensors(coordinator, entry.entry_id))
    devices.extend(build_host_binary_sensors(coordinator, entry.entry_id))

    if coordinator.zone_status is not None:
        for zone in coordinator.zone_status.zone_list:
            zone_config = coordinator.devices.get(zone.zone.id)
            detector_type: DetectorType | None
            if zone_config is not None:
                _LOGGER.debug("Adding device with zone config: %s", zone)
                _LOGGER.debug("+ config: %s", zone_config)
                detector_type = zone_config.detector_type
                device_registry.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    # connections={},
                    identifiers={
                        (DOMAIN, str(entry.entry_id) + "-" + str(zone_config.id))
                    },
                    manufacturer="HikVision"
                    if zone.zone.model is not None
                    else "Unknown",
                    # suggested_area=zone.zone.,
                    name=zone_config.zone_name,
                    via_device=(DOMAIN, str(coordinator.mac)),
                    model=zone_device_model(zone.zone.model, detector_type),
                    sw_version=zone.zone.version,
                )
            else:
                _LOGGER.debug("Zone config empty")
                _LOGGER.debug("Adding device: %s", zone)
                detector_type = zone.zone.detector_type
                device_registry.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    # connections={},
                    identifiers={
                        (DOMAIN, str(entry.entry_id) + "-" + str(zone.zone.id))
                    },
                    manufacturer="HikVision"
                    if zone.zone.model is not None
                    else "Unknown",
                    # suggested_area=zone.zone.,
                    name=zone.zone.name,
                    via_device=(DOMAIN, str(coordinator.mac)),
                    model=zone_device_model(zone.zone.model, detector_type),
                    sw_version=zone.zone.version,
                )

            _LOGGER.debug(
                "Compare %s is %s == %s",
                detector_type,
                detector_type is DetectorType.MAGNET_SHOCK_DETECTOR,
                detector_type == DetectorType.MAGNET_SHOCK_DETECTOR,
            )
            # Specific entity
            if (
                detector_type == DetectorType.WIRELESS_EXTERNAL_MAGNET_DETECTOR
                and zone.zone.magnet_open_status is not None
            ):
                devices.append(
                    HikWirelessExtMagnetDetector(coordinator, zone.zone, entry.entry_id)
                )
            if (
                detector_type
                in (
                    DetectorType.DOOR_MAGNETIC_CONTACT_DETECTOR,
                    DetectorType.SLIM_MAGNETIC_CONTACT,
                )
                and zone.zone.magnet_open_status is not None
            ):
                devices.append(
                    HikMagneticContactDetector(coordinator, zone.zone, entry.entry_id)
                )
            if (
                detector_type is DetectorType.MAGNET_SHOCK_DETECTOR
                and zone.zone.magnet_shock_current_status is not None
            ):
                if zone.zone.magnet_shock_current_status.magnet_tilt_status is not None:
                    devices.append(
                        HikMagnetTiltDetector(coordinator, zone.zone, entry.entry_id)
                    )
                if zone.zone.magnet_shock_current_status.magnet_open_status is not None:
                    devices.append(
                        HikMagnetOpenDetector(coordinator, zone.zone, entry.entry_id)
                    )
                if (
                    zone.zone.magnet_shock_current_status.magnet_shock_status
                    is not None
                ):
                    devices.append(
                        HikMagnetShockDetector(coordinator, zone.zone, entry.entry_id)
                    )
            if (
                detector_type in MOTION_DETECTOR_TYPES
                and zone.zone.status is not None
            ):
                devices.append(
                    HikMotionDetector(coordinator, zone.zone, entry.entry_id)
                )
            if zone.zone.tamper_evident is not None:
                devices.append(
                    HikTamperDetection(coordinator, zone.zone, entry.entry_id)
                )
            if zone.zone.bypassed is not None:
                devices.append(
                    HikBypassDetection(coordinator, zone.zone, entry.entry_id)
                )
            if zone.zone.armed is not None:
                devices.append(HikArmedInfo(coordinator, zone.zone, entry.entry_id))
            if zone.zone.alarm is not None:
                devices.append(HikAlarmInfo(coordinator, zone.zone, entry.entry_id))
            if zone.zone.stay_away is not None:
                devices.append(HikStayAwayInfo(coordinator, zone.zone, entry.entry_id))
            if zone.zone.is_via_repeater is not None:
                devices.append(
                    HikIsViaRepeaterInfo(coordinator, zone.zone, entry.entry_id)
                )
            if zone.zone.charge is not None:
                devices.append(
                    HikBinaryBatteryInfo(coordinator, zone.zone, entry.entry_id)
                )
    _LOGGER.debug("setting up - sensors: %s", ",".join(x.name for x in devices))
    async_add_entities(devices, False)

    # Keep known IDs when a remote disappears. Its existing entity can recover.
    known_remotes = set(coordinator.remotes)

    @callback
    def discover_remotes() -> None:
        if not coordinator.last_update_success:
            return
        new_ids = coordinator.remotes.keys() - known_remotes
        if new_ids:
            async_add_entities([
                HikRemoteBattery(coordinator, entry.entry_id, remote_id)
                for remote_id in sorted(new_ids)
            ])
            known_remotes.update(new_ids)

    entry.async_on_unload(coordinator.async_add_listener(discover_remotes))


class HikWirelessExtMagnetDetector(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision external magnet detector."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-magnet-{zone.id}"
        self._attr_icon = "mdi:magnet"
        self._attr_device_class = BinarySensorDeviceClass.SAFETY
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "magnet", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Magnet presence"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].magnet_open_status
            if value is True:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet-on"
            elif value is False:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet"
            else:
                self._attr_is_on = None
                self._attr_state = None
                self._attr_available = False
                self._attr_icon = "mdi:help"
        else:
            self._attr_is_on = None
            self._attr_state = None
            self._attr_available = False
            self._attr_icon = "mdi:help"
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].magnet_open_status
            if value is True or value is False:
                return value
        return None


class HikMagneticContactDetector(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision external magnet detector."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-magnet-{zone.id}"
        self._attr_device_class = BinarySensorDeviceClass.SAFETY
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "magnet", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Magnet presence"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].magnet_open_status
            if value is True:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet-on"
            elif value is False:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet"
            else:
                self._attr_is_on = None
                self._attr_state = None
                self._attr_available = False
                self._attr_icon = "mdi:help"
        else:
            self._attr_is_on = None
            self._attr_state = None
            self._attr_available = False
            self._attr_icon = "mdi:help"
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].magnet_open_status
            if value is True or value is False:
                return value
        return None


class HikMagnetShockDetector(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision external magnet detector."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-magnet-shock-{zone.id}"
        self._attr_device_class = BinarySensorDeviceClass.SAFETY
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "magnet-shock", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Magnet shock detection"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].magnet_shock_current_status
        ):
            value = self.coordinator.zones[
                self.zone.id
            ].magnet_shock_current_status.magnet_shock_status
            if value is True:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet-on"
            elif value is False:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet"
            else:
                self._attr_is_on = None
                self._attr_available = False
                self._attr_icon = "mdi:help"
        else:
            self._attr_is_on = None
            self._attr_available = False
            self._attr_icon = "mdi:help"
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].magnet_shock_current_status
        ):
            return self.coordinator.zones[
                self.zone.id
            ].magnet_shock_current_status.magnet_shock_status
        else:
            return None


class HikMagnetOpenDetector(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision external magnet detector."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-magnet-open-{zone.id}"
        self._attr_device_class = BinarySensorDeviceClass.SAFETY
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "magnet-open", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Magnet open detection"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].magnet_shock_current_status
        ):
            value = self.coordinator.zones[
                self.zone.id
            ].magnet_shock_current_status.magnet_open_status
            if value is True:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet-on"
            elif value is False:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet"
            else:
                self._attr_is_on = None
                self._attr_available = False
                self._attr_icon = "mdi:help"
        else:
            self._attr_is_on = None
            self._attr_available = False
            self._attr_icon = "mdi:help"
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].magnet_shock_current_status
        ):
            return self.coordinator.zones[
                self.zone.id
            ].magnet_shock_current_status.magnet_open_status
        else:
            return None


class HikMagnetTiltDetector(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision external magnet detector."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-magnet-tilt-{zone.id}"
        self._attr_device_class = BinarySensorDeviceClass.SAFETY
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "magnet-tilt", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Magnet tilt detection"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].magnet_shock_current_status
        ):
            value = self.coordinator.zones[
                self.zone.id
            ].magnet_shock_current_status.magnet_tilt_status
            if value is True:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet-on"
            elif value is False:
                self._attr_is_on = value
                self._attr_available = True
                self._attr_icon = "mdi:magnet"
            else:
                self._attr_is_on = None
                self._attr_available = False
                self._attr_icon = "mdi:help"
        else:
            self._attr_is_on = None
            self._attr_available = False
            self._attr_icon = "mdi:help"
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].magnet_shock_current_status
        ):
            return self.coordinator.zones[
                self.zone.id
            ].magnet_shock_current_status.magnet_tilt_status
        else:
            return None


class HikMotionDetector(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision PIR / motion detector."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-motion-{zone.id}"
        self._attr_device_class = BinarySensorDeviceClass.MOTION
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "motion", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Motion"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].status is not None
        ):
            triggered = (
                self.coordinator.zones[self.zone.id].status is Status.TRIGGER
            )
            self._attr_is_on = triggered
            self._attr_available = True
        else:
            self._attr_is_on = None
            self._attr_available = False
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].status is not None
        ):
            return self.coordinator.zones[self.zone.id].status is Status.TRIGGER
        return None


class HikTamperDetection(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision tamper detection."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-tamper-{zone.id}"
        self._attr_icon = "mdi:electric-switch"
        self._attr_device_class = BinarySensorDeviceClass.TAMPER
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "tamper", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Tamper"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].tamper_evident
            self._attr_is_on = value
            self._attr_available = True
        else:
            self._attr_state = None
            self._attr_available = False

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            return self.coordinator.zones[self.zone.id].tamper_evident
        else:
            return False


class HikBypassDetection(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision bypass detection."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-bypass-{zone.id}"
        self._attr_icon = "mdi:alarm-light-off"
        self._attr_device_class = BinarySensorDeviceClass.SAFETY
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "bypass", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Bypass"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].bypassed
            self._attr_is_on = value
            self._attr_available = True
        else:
            self._attr_is_on = None
            self._attr_available = False

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            return self.coordinator.zones[self.zone.id].bypassed
        else:
            return False


class HikArmedInfo(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Zone armed diagnostic.

    Device class lock shows on as Unlocked and off as Locked. zone.armed stays
    the panel flag; is_on is its inverse. A missing zone or a non-boolean
    armed flag is unknown, and the entity is unavailable.
    """

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-armed-{zone.id}"
        self._attr_icon = "mdi:lock"
        self._attr_device_class = BinarySensorDeviceClass.LOCK
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "armed", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Armed"

    @property
    def is_on(self) -> bool | None:
        """Return False when armed (Locked) and True when disarmed (Unlocked)."""
        zone = (self.coordinator.zones or {}).get(self.zone.id)
        armed = getattr(zone, "armed", None)
        return not armed if isinstance(armed, bool) else None

    @property
    def available(self) -> bool:
        """False until a successful refresh has a boolean armed flag."""
        return super().available and self.is_on is not None


class HikAlarmInfo(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision alarm status."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-alarm-{zone.id}"
        self._attr_icon = "mdi:alarm-light"
        self._attr_device_class = BinarySensorDeviceClass.LOCK
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "alarm", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Alarm"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].alarm
            self._attr_is_on = value
            self._attr_available = True
        else:
            self._attr_is_on = None
            self._attr_available = False

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            return self.coordinator.zones[self.zone.id].alarm
        else:
            return False


class HikStayAwayInfo(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision Stay away status."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-stayaway-{zone.id}"
        self._attr_icon = "mdi:shield-lock-outline"
        self._attr_device_class = BinarySensorDeviceClass.LOCK
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "stayaway", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Stay away"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].stay_away
            self._attr_is_on = value
            self._attr_available = True
        else:
            self._attr_is_on = None
            self._attr_available = False

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            return self.coordinator.zones[self.zone.id].stay_away
        else:
            return False


class HikIsViaRepeaterInfo(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision is via repeater status."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-isviarepeater-{zone.id}"
        self._attr_icon = "mdi:google-circles-extended"
        self._attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "isviarepeater", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Is via repeater"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            value = self.coordinator.zones[self.zone.id].is_via_repeater
            self._attr_is_on = value
            self._attr_available = True
        else:
            self._attr_is_on = None
            self._attr_available = False

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if self.coordinator.zones and self.coordinator.zones[self.zone.id]:
            return self.coordinator.zones[self.zone.id].is_via_repeater
        else:
            return False


class HikBinaryBatteryInfo(CoordinatorEntity, HikDevice, BinarySensorEntity):
    """Representation of Hikvision binary battery info."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{self.coordinator.device_name}-battery-low-{zone.id}"
        self._attr_icon = "mdi:battery"
        self._attr_device_class = BinarySensorDeviceClass.BATTERY
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "battery-low", zone.id
        )

    @property
    def name(self) -> str | None:
        return "Battery low"

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].charge is not None
        ):
            value = self.coordinator.zones[self.zone.id].charge == "lowPower"
            self._attr_is_on = value
            self._attr_available = True
        else:
            self._attr_is_on = None
            self._attr_available = False
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if (
            self.coordinator.zones
            and self.coordinator.zones[self.zone.id]
            and self.coordinator.zones[self.zone.id].charge is not None
        ):
            return self.coordinator.zones[self.zone.id].charge == "lowPower"
        else:
            return False
