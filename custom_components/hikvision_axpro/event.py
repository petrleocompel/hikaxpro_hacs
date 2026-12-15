"""Receive-only AX Pro CID events. The alarm state still comes from polling."""

from __future__ import annotations

from collections.abc import Mapping

from homeassistant.components.event import DOMAIN as EVENT_DOMAIN, EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikAxProDataUpdateCoordinator
from .cid_details import CID_ARMING_MODES, CID_DIRECTIONS
from .const import DATA_COORDINATOR, DATA_LIVE, DOMAIN
from .entity_id import build_entity_id
from .live_stream import EVENT_ARM_AND_DISARM, EVENT_ZONE_ALARM_TAMPER, LiveStream


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    if live := data.get(DATA_LIVE):
        async_add_entities([HikPanelEvent(data[DATA_COORDINATOR], entry.entry_id, live)])


class HikPanelEvent(EventEntity):
    """Expose the observed category, sequence number, and validated event metadata."""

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
    def _receive(
        self, event_type: str, details: Mapping[str, int | str] | None = None
    ) -> None:
        # HA timestamps events to milliseconds. Distinguish two different
        # records even when one network read delivers both in the same ms.
        self._sequence += 1
        attributes: dict[str, int | str] = {"sequence": self._sequence}
        if isinstance(details, Mapping):
            area_id = details.get("area_id")
            if type(area_id) is int and area_id >= 0:
                attributes["area_id"] = area_id
            if event_type == EVENT_ZONE_ALARM_TAMPER:
                zone_id = details.get("zone_id")
                if type(zone_id) is int and zone_id >= 0:
                    attributes["zone_id"] = zone_id
            elif event_type == EVENT_ARM_AND_DISARM:
                direction = details.get("direction")
                if type(direction) is str and direction in CID_DIRECTIONS:
                    attributes["direction"] = direction
                    mode = details.get("arming_mode")
                    if type(mode) is str and mode in CID_ARMING_MODES:
                        attributes["arming_mode"] = mode
        self._trigger_event(event_type, attributes)
        self.async_write_ha_state()
