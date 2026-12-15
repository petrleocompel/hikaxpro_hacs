"""Sensors for Hikvision AX Pro."""

from __future__ import annotations

import logging

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HikAxProDataUpdateCoordinator
from .const import DATA_COORDINATOR, DATA_LIVE, DATA_STREAM, DOMAIN
from .diagnostic_values import finite_number, nonempty_text, percentage
from .entity_discovery import track_diagnostics, track_zone_entities
from .entity_id import build_entity_id
from .hik_device import HikDevice
from .live_stream import LiveStream
from .model import DetectorType, Status, Zone
from .host_entities import HikPanelEntity, HikRefreshDuration, HikRefreshFailures, build_host_sensors
from .peripheral_entities import (
    build_peripheral_sensors,
    register_peripheral_devices,
)
from .siren_entities import build_siren_sensors, register_siren_devices
from .stream_observation import StreamObservation

_LOGGER = logging.getLogger(__name__)


def _zone_entities(zone: Zone, detector: DetectorType | None):
    """Offer measurements only when the zone reports them or implies support."""
    if detector == DetectorType.WIRELESS_TEMPERATURE_HUMIDITY_DETECTOR or zone.humidity is not None:
        yield "humidity", HikHumidity
    if zone.temperature is not None:
        yield "temperature", HikTemperature
    # Some detectors report a categorical charge before the percentage (#197).
    if zone.charge_value is not None or zone.charge is not None:
        yield "battery", HikBatteryInfo
    if zone.charge is not None:
        yield "charge", HikChargeStatus
    if zone.signal is not None:
        yield "signal", HikSignalInfo
    if zone.status is not None:
        yield "status", HikStatusInfo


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
        build_siren_sensors, build_peripheral_sensors, build_host_sensors,
    )
    if observation := hass.data[DOMAIN][entry.entry_id].get(DATA_STREAM):
        devices.append(HikStreamProbeStatus(coordinator, entry.entry_id, observation))
    if live := hass.data[DOMAIN][entry.entry_id].get(DATA_LIVE):
        devices.append(HikLiveStreamStatus(coordinator, entry.entry_id, live))
    devices.append(HikRefreshDuration(coordinator, entry.entry_id))
    devices.append(HikRefreshFailures(coordinator, entry.entry_id))
    devices.extend(
        track_zone_entities(coordinator, entry, device_registry, async_add_entities, _zone_entities)
    )
    _LOGGER.debug("Setting up %s sensors", len(devices))
    async_add_entities(devices, False)


_STATUS_ICONS = {
    Status.OFFLINE.value: "mdi:signal-off",
    Status.NOT_RELATED.value: "mdi:help",
    Status.ONLINE.value: "mdi:access-point-check",
    Status.TRIGGER.value: "mdi:alarm-light",
    Status.BREAK_DOWN.value: "mdi:image-broken-variant",
    Status.HEART_BEAT_ABNORMAL.value: "mdi:heart-broken",
}


def _zone_status(value: object) -> str | None:
    """Return the Status enum value string when valid, else None."""
    if isinstance(value, Status):
        return value.value
    if isinstance(value, str):
        try:
            return Status(value).value
        except ValueError:
            return None
    return None


class _HikZoneSensor(CoordinatorEntity, HikDevice, SensorEntity):
    """Shared base for zone sensors backed by the current coordinator snapshot."""

    coordinator: HikAxProDataUpdateCoordinator
    _unique_key: str
    _entity_key: str
    _zone_field: str
    _sensor_name: str

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, zone: Zone, entry_id: str
    ) -> None:
        """Create the entity with a DataUpdateCoordinator."""
        super().__init__(coordinator)
        self.zone = zone
        self._ref_id = entry_id
        self._attr_unique_id = f"{entry_id}-{self._unique_key}-{zone.id}"
        self._attr_has_entity_name = True
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, self._entity_key, zone.id
        )

    @property
    def name(self) -> str | None:
        """Return the sensor name."""
        return self._sensor_name

    def _current_zone(self) -> Zone | None:
        return (self.coordinator.zones or {}).get(self.zone.id)

    def _validate_value(self, value: object) -> float | int | str | None:
        if self._zone_field in ("humidity", "charge_value"):
            return percentage(value)
        return finite_number(value)

    @property
    def native_value(self) -> float | int | str | None:
        """Read and validate the current field from the coordinator zone snapshot."""
        zone = self._current_zone()
        if zone is None:
            return None
        return self._validate_value(getattr(zone, self._zone_field, None))

    @property
    def available(self) -> bool:
        """Return True only when the coordinator succeeded and the snapshot value is valid."""
        return bool(super().available) and self.native_value is not None


class HikTemperature(_HikZoneSensor):
    """Zone temperature in degrees Celsius."""

    _unique_key = "temp"
    _entity_key = "temperature"
    _zone_field = "temperature"
    _sensor_name = "Temperature"
    _attr_icon = "mdi:thermometer"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT


class HikHumidity(_HikZoneSensor):
    """Relative humidity reported by the zone."""

    _unique_key = "humid"
    _entity_key = "humidity"
    _zone_field = "humidity"
    _sensor_name = "Humidity"
    _attr_icon = "mdi:cloud-percent"
    _attr_device_class = SensorDeviceClass.HUMIDITY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT


class HikBatteryInfo(_HikZoneSensor):
    """Representation of Hikvision battery status."""

    _unique_key = "battery"
    _entity_key = "battery"
    _zone_field = "charge_value"
    _sensor_name = "Battery"
    _attr_icon = "mdi:battery"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_device_class = SensorDeviceClass.BATTERY


class HikChargeStatus(_HikZoneSensor):
    """Categorical battery charge status (normal / lowPower / …)."""

    _unique_key = "charge"
    _entity_key = "charge"
    _zone_field = "charge"
    _sensor_name = "Charge status"
    _attr_icon = "mdi:battery-heart-variant"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def _validate_value(self, value: object) -> str | None:
        return nonempty_text(value)


class HikSignalInfo(_HikZoneSensor):
    """Representation of Hikvision signal status."""

    _unique_key = "signal"
    _entity_key = "signal"
    _zone_field = "signal"
    _sensor_name = "Signal"
    _attr_icon = "mdi:signal"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT


class HikStatusInfo(_HikZoneSensor):
    """Zone status reported by the panel."""

    _unique_key = "status"
    _entity_key = "status"
    _zone_field = "status"
    _sensor_name = "Status"

    def _validate_value(self, value: object) -> str | None:
        return _zone_status(value)

    @property
    def icon(self) -> str | None:
        """Return the icon to use in the frontend, if any."""
        value = self.native_value
        return _STATUS_ICONS.get(value) if isinstance(value, str) else None


class HikStreamProbeStatus(HikPanelEntity, SensorEntity):
    """Latest manual observation, including partial counts on timeout."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "stream_probe"
    _attr_icon = "mdi:access-point-network"

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str,
        observation: StreamObservation,
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._observation = observation
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = list(observation.statuses)
        self._attr_unique_id = f"{entry_id}-stream-probe-status"
        self.entity_id = build_entity_id(SENSOR_DOMAIN, coordinator.device_name, "stream_probe_status")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._observation.listen(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return self._observation.status

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        return self._observation.counts()


class HikLiveStreamStatus(HikPanelEntity, SensorEntity):
    """Report the listener independently of the most recent polling result."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "live_stream"
    _attr_icon = "mdi:access-point-network"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(LiveStream.statuses)

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str, live: LiveStream
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._live = live
        self._attr_unique_id = f"{entry_id}-live-stream-status"
        self.entity_id = build_entity_id(SENSOR_DOMAIN, coordinator.device_name, "live_stream_status")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._live.listen(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return self._live.status

    @property
    def extra_state_attributes(self) -> dict:
        attrs = self._live.snapshot()
        attrs.pop("status", None)
        return attrs
