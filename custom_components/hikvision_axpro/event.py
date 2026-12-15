"""Receive-only AX Pro CID events. The alarm state still comes from polling."""

from __future__ import annotations

from homeassistant.components.event import DOMAIN as EVENT_DOMAIN, EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikAxProDataUpdateCoordinator
from .const import DATA_COORDINATOR, DATA_LIVE, DOMAIN
from .entity_id import build_entity_id
from .live_stream import LiveStream


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    if live := data.get(DATA_LIVE):
        async_add_entities([HikPanelEvent(data[DATA_COORDINATOR], entry.entry_id, live)])


class HikPanelEvent(EventEntity):
    """Expose only the observed category and an entry-local sequence number."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "panel_event"
    _attr_icon = "mdi:alarm-light-outline"
    _attr_event_types = list(LiveStream.event_types)

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str, live: LiveStream
    ) -> None:
        self._live = live
        self._sequence = 0
        self._attr_unique_id = f"{entry_id}-panel-event"
        self.entity_id = build_entity_id(EVENT_DOMAIN, coordinator.device_name, "panel_event")
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(coordinator.mac))})

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._live.listen_event(self._receive))

    @callback
    def _receive(self, event_type: str) -> None:
        # HA timestamps events to milliseconds. Distinguish two different
        # records even when one network read delivers both in the same ms.
        self._sequence += 1
        self._trigger_event(event_type, {"sequence": self._sequence})
        self.async_write_ha_state()
