"""Panel communication, refresh, health, power and battery diagnostics."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfElectricPotential
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HikAxProDataUpdateCoordinator
from .const import DOMAIN
from .diagnostic_values import battery_index, finite_number, nonempty_text, percentage
from .entity_id import build_entity_id
from .host_diagnostics import (
    ac_power_is_on,
    communication_values,
    host_fault_count,
    host_health_summary,
    host_tamper_evident,
)


_LINK_NAMES = {
    "wired": "LAN",
    "wifi": "Wi-Fi",
    "mobile": "Mobile network",
    "cloud": "Cloud",
    "ip-conflict": "LAN IP conflict",
}
_SIGNAL_NAMES = {"wifi-signal": "Wi-Fi signal level", "mobile-signal": "Mobile signal level"}


def build_host_binary_sensors(
    coordinator: HikAxProDataUpdateCoordinator, entry_id: str
) -> list[BinarySensorEntity]:
    """Register once so a failed initial read can recover on the next poll."""
    values = communication_values(getattr(coordinator, "host_status", None))
    return [
        HikAcPowerBinary(coordinator, entry_id),
        HikHostTamperBinary(coordinator, entry_id),
        *(HikNetworkBinary(coordinator, entry_id, key) for key in _LINK_NAMES if key in values),
    ]


def build_host_sensors(
    coordinator: HikAxProDataUpdateCoordinator, entry_id: str
) -> list[SensorEntity]:
    """Register host diagnostics and the batteries known at setup."""
    entities: list[SensorEntity] = []
    for battery_id, battery in battery_index(coordinator.hub_batteries).items():
        entities.append(
            HikHubBatteryPercent(coordinator, entry_id, battery_id=battery_id)
        )
        if battery.get("status") is not None:
            entities.append(
                HikHubBatteryStatus(coordinator, entry_id, battery_id=battery_id)
            )
        if battery.get("voltage") is not None:
            entities.append(
                HikHubBatteryVoltage(coordinator, entry_id, battery_id=battery_id)
            )
    entities.append(HikHostStatusSensor(coordinator, entry_id))
    entities.append(HikHostFaultCountSensor(coordinator, entry_id))
    values = communication_values(getattr(coordinator, "host_status", None))
    entities.extend(
        HikSignalLevel(coordinator, entry_id, key) for key in _SIGNAL_NAMES if key in values
    )
    return entities


class HikPanelEntity(CoordinatorEntity):
    """Entities attached to the main panel device."""

    coordinator: HikAxProDataUpdateCoordinator
    _ref_id: str

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator)
        self._ref_id = entry_id

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, str(self.coordinator.mac))},
            manufacturer="HikVision",
            name=self.coordinator.device_name or "AX Pro",
            model=self.coordinator.device_model,
        )


class HikNetworkBinary(HikPanelEntity, BinarySensorEntity):
    """Report each panel link independently of the connection to Home Assistant."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str, key: str
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._key = key
        self._attr_name = _LINK_NAMES[key]
        self._attr_device_class = (
            BinarySensorDeviceClass.PROBLEM if key == "ip-conflict"
            else BinarySensorDeviceClass.CONNECTIVITY
        )
        self._attr_unique_id = f"{entry_id}-communication-{key}"
        self.entity_id = build_entity_id(
            BINARY_SENSOR_DOMAIN, coordinator.device_name, "communication", key
        )

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        value = communication_values(self.coordinator.host_status).get(self._key)
        return value if isinstance(value, bool) else None


class HikSignalLevel(HikPanelEntity, SensorEntity):
    """Vendor signal level from zero to four."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str, key: str
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._key = key
        self._attr_name = _SIGNAL_NAMES[key]
        self._attr_unique_id = f"{entry_id}-communication-{key}"
        self.entity_id = build_entity_id(SENSOR_DOMAIN, coordinator.device_name, "communication", key)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> int | None:
        return communication_values(self.coordinator.host_status).get(self._key)


class HikRefreshDuration(HikPanelEntity, SensorEntity):
    """Duration of the latest successful refresh across all status calls."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Refresh duration"
    _attr_native_unit_of_measurement = "ms"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"{entry_id}-refresh-duration"
        self.entity_id = build_entity_id(SENSOR_DOMAIN, coordinator.device_name, "refresh_duration")

    @property
    def native_value(self) -> int | None:
        return self.coordinator.duration_ms


class HikRefreshFailures(HikPanelEntity, SensorEntity):
    """Local counter remains readable even when the last refresh failed."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Failed refreshes"

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"{entry_id}-refresh-failures"
        self.entity_id = build_entity_id(SENSOR_DOMAIN, coordinator.device_name, "refresh_failures")

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> int:
        return self.coordinator.poll_statistics.failures


class HikAcPowerBinary(HikPanelEntity, BinarySensorEntity):
    """AC mains presence from acPowerStatus, with host ACConnect as fallback."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"{entry_id}-ac-power"
        self._attr_name = "AC power"
        self._attr_has_entity_name = True
        self._attr_device_class = BinarySensorDeviceClass.POWER
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self.entity_id = build_entity_id(
            BINARY_SENSOR_DOMAIN, coordinator.device_name, "ac_power"
        )

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        return ac_power_is_on(
            self.coordinator.ac_power_status, self.coordinator.host_status_node
        )


class HikHostStatusSensor(HikPanelEntity, SensorEntity):
    """Compact host status summary (best-effort from host JSON)."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"{entry_id}-host-status"
        self._attr_name = "Host status"
        self._attr_has_entity_name = True
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "host_status"
        )

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> str | None:
        return host_health_summary(self.coordinator.host_status_node)


class HikHostFaultCountSensor(HikPanelEntity, SensorEntity):
    """Diagnostic count of host faults. Independent of the alarm panel state."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"{entry_id}-host-fault-count"
        self._attr_name = "Fault count"
        self._attr_has_entity_name = True
        self._attr_icon = "mdi:alert-circle-outline"
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "host_fault_count"
        )

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> int | None:
        return host_fault_count(self.coordinator.host_status_node)


class HikHostTamperBinary(HikPanelEntity, BinarySensorEntity):
    """Panel tamper. Independent of the alarm panel state."""

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"{entry_id}-host-tamper"
        self._attr_name = "Host tamper"
        self._attr_has_entity_name = True
        self._attr_device_class = BinarySensorDeviceClass.TAMPER
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self.entity_id = build_entity_id(
            BINARY_SENSOR_DOMAIN, coordinator.device_name, "host_tamper"
        )

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        return host_tamper_evident(self.coordinator.host_status_node)


def _battery_node(
    coordinator: HikAxProDataUpdateCoordinator, battery_id: int
) -> dict[str, Any] | None:
    """Read a battery only when its ID is unique in the current snapshot."""
    return battery_index(coordinator.hub_batteries).get(battery_id)


class _HubSnapshotSensor(HikPanelEntity, SensorEntity):
    """Hub battery reading taken from the current coordinator snapshot."""

    _battery_id: int

    def _reading(self) -> int | float | str | None:
        raise NotImplementedError

    @property
    def native_value(self) -> int | float | str | None:
        return self._reading()

    @property
    def available(self) -> bool:
        return bool(super().available) and self.native_value is not None


class HikHubBatteryPercent(_HubSnapshotSensor):
    """Hub battery percentage from /status/batteries."""

    def __init__(
        self,
        coordinator: HikAxProDataUpdateCoordinator,
        entry_id: str,
        *,
        battery_id: int,
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._battery_id = battery_id
        self._attr_unique_id = f"{entry_id}-hub-battery-{battery_id}"
        self._attr_name = (
            "Hub battery" if battery_id in (0, 1) else f"Hub battery {battery_id}"
        )
        self._attr_has_entity_name = True
        self._attr_device_class = SensorDeviceClass.BATTERY
        self._attr_native_unit_of_measurement = PERCENTAGE
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "hub_battery", battery_id
        )

    def _reading(self) -> int | float | None:
        node = _battery_node(self.coordinator, self._battery_id)
        if node is None:
            return None
        return percentage(node.get("percent"))


class HikHubBatteryStatus(_HubSnapshotSensor):
    """Hub battery categorical status."""

    def __init__(
        self,
        coordinator: HikAxProDataUpdateCoordinator,
        entry_id: str,
        *,
        battery_id: int,
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._battery_id = battery_id
        self._attr_unique_id = (
            f"{entry_id}-hub-battery-status-{battery_id}"
        )
        self._attr_name = (
            "Hub battery status"
            if battery_id in (0, 1)
            else f"Hub battery {battery_id} status"
        )
        self._attr_has_entity_name = True
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "hub_battery_status", battery_id
        )

    def _reading(self) -> str | None:
        node = _battery_node(self.coordinator, self._battery_id)
        if node is None:
            return None
        return nonempty_text(node.get("status"))


class HikHubBatteryVoltage(_HubSnapshotSensor):
    """Hub battery voltage."""

    def __init__(
        self,
        coordinator: HikAxProDataUpdateCoordinator,
        entry_id: str,
        *,
        battery_id: int,
    ) -> None:
        super().__init__(coordinator, entry_id)
        self._battery_id = battery_id
        self._attr_unique_id = (
            f"{entry_id}-hub-battery-voltage-{battery_id}"
        )
        self._attr_name = (
            "Hub battery voltage"
            if battery_id in (0, 1)
            else f"Hub battery {battery_id} voltage"
        )
        self._attr_has_entity_name = True
        self._attr_device_class = SensorDeviceClass.VOLTAGE
        self._attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self.entity_id = build_entity_id(
            SENSOR_DOMAIN, coordinator.device_name, "hub_battery_voltage", battery_id
        )

    def _reading(self) -> int | float | None:
        node = _battery_node(self.coordinator, self._battery_id)
        if node is None:
            return None
        return finite_number(node.get("voltage"))
