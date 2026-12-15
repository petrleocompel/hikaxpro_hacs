"""Panel control and diagnostic buttons."""

from __future__ import annotations

import logging

from homeassistant.components.button import (
    DOMAIN as BUTTON_DOMAIN,
    ButtonEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HikAxProDataUpdateCoordinator
from .const import DATA_COORDINATOR, DATA_STREAM, DOMAIN
from .entity_id import build_entity_id
from .stream_observation import StreamObservation

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Gate control buttons on capabilities and add the read-only test separately."""
    coordinator: HikAxProDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id][
        DATA_COORDINATOR
    ]
    entities: list[ButtonEntity] = []
    if coordinator.one_key_alarm_supported is True:
        entities.append(HikOneKeyAlarmButton(coordinator, entry.entry_id))
        entities.append(HikOneKeyAlarmClearButton(coordinator, entry.entry_id))
    if observation := hass.data[DOMAIN][entry.entry_id].get(DATA_STREAM):
        for action in ("start", "extended", "stop"):
            entities.append(HikStreamProbeButton(coordinator, entry.entry_id, observation, action))
    _LOGGER.debug("Setting up %s buttons", len(entities))
    async_add_entities(entities, False)


class HikOneKeyAlarmButton(CoordinatorEntity, ButtonEntity):
    """Trigger one-key / panic alarm (HostControlCap.isSptOneKeyAlarmCtrl)."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator)
        self._ref_id = entry_id
        self._attr_has_entity_name = True
        self._attr_name = "One-key alarm"
        self._attr_icon = "mdi:alarm-light"
        self._attr_unique_id = f"{entry_id}-one-key-alarm"
        self.entity_id = build_entity_id(
            BUTTON_DOMAIN, coordinator.device_name, "one_key_alarm"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(coordinator.mac))},
            manufacturer="HikVision",
            name=coordinator.device_name or "AX Pro",
            model=coordinator.device_model,
        )

    @property
    def available(self) -> bool:
        return self.coordinator.one_key_alarm_supported is True

    async def async_press(self) -> None:
        """Sound the panel one-key alarm."""
        await self.coordinator.one_key_alarm_on()
        await self.coordinator.async_request_refresh()


class HikOneKeyAlarmClearButton(CoordinatorEntity, ButtonEntity):
    """Clear / silence one-key alarm."""

    coordinator: HikAxProDataUpdateCoordinator

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator)
        self._ref_id = entry_id
        self._attr_has_entity_name = True
        self._attr_name = "Clear one-key alarm"
        self._attr_icon = "mdi:alarm-light-off"
        self._attr_unique_id = f"{entry_id}-one-key-alarm-clear"
        self.entity_id = build_entity_id(
            BUTTON_DOMAIN, coordinator.device_name, "one_key_alarm_clear"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, str(coordinator.mac))},
            manufacturer="HikVision",
            name=coordinator.device_name or "AX Pro",
            model=coordinator.device_model,
        )

    @property
    def available(self) -> bool:
        return self.coordinator.one_key_alarm_supported is True

    async def async_press(self) -> None:
        """Silence the one-key alarm."""
        await self.coordinator.one_key_alarm_off()
        await self.coordinator.async_request_refresh()


class HikStreamProbeButton(CoordinatorEntity, ButtonEntity):
    """Start or stop a local observation without sending panel commands."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:access-point-network"

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str,
        observation: StreamObservation, action: str = "start",
    ) -> None:
        super().__init__(coordinator)
        self._observation = observation
        self._action = action
        self._attr_translation_key = "stream_probe" if action == "start" else f"stream_probe_{action}"
        if action == "stop":
            self._attr_icon = "mdi:stop-circle-outline"
        self._attr_unique_id = f"{entry_id}-stream-probe-{action}"
        self.entity_id = build_entity_id(
            BUTTON_DOMAIN, coordinator.device_name, f"stream_probe_{action}"
        )
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(coordinator.mac))})

    @property
    def available(self) -> bool:
        # A local stop must work even when a regular status read failed.
        return self._action == "stop" or super().available

    async def async_press(self) -> None:
        if self._action == "stop":
            await self._observation.stop()
        else:
            self._observation.start(extended=self._action == "extended")
