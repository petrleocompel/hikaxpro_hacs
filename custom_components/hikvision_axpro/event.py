"""Receive-only AX Pro CID events. The alarm state still comes from polling."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from functools import partial
from typing import Final

from homeassistant.components.event import DOMAIN as EVENT_DOMAIN, EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikAxProDataUpdateCoordinator
from .arming_summary import ArmingSummary, ArmingSummaryAggregator
from .cid_details import CID_ARMING_MODES, CID_DIRECTIONS
from .const import DATA_COORDINATOR, DATA_LIVE, DOMAIN
from .entity_discovery import track_zone_entities
from .entity_id import build_entity_id
from .live_stream import (
    EVENT_ARM_AND_DISARM,
    EVENT_ZONE_ALARM_TAMPER,
    STATUS_AUTH_REQUIRED,
    STATUS_CONNECTING,
    STATUS_LISTENING,
    STATUS_RETRYING,
    STATUS_STOPPED,
    STATUS_UNSUPPORTED,
    LiveStream,
)
from .model import DetectorType, Zone

_FLUSH_ON_LEAVE_LISTENING_STATUSES: Final[frozenset[str]] = frozenset(
    {
        STATUS_CONNECTING,
        STATUS_RETRYING,
        STATUS_AUTH_REQUIRED,
        STATUS_UNSUPPORTED,
    }
)


def _exact_non_negative_int(value: object) -> int | None:
    """Return value when it is an exact non-negative int (0 valid, never bool)."""
    return value if type(value) is int and value >= 0 else None


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    if live := data.get(DATA_LIVE):
        coordinator: HikAxProDataUpdateCoordinator = data[DATA_COORDINATOR]
        create_zone_event = partial(HikZoneAlarmEvent, live=live)

        def zone_events(zone: Zone, _detector: DetectorType | None):
            if _exact_non_negative_int(zone.id) is not None:
                yield "zone-alarm-event", create_zone_event

        entities: list[EventEntity] = [
            HikPanelEvent(coordinator, entry.entry_id, live),
            HikLastZoneAlarmEvent(coordinator, entry.entry_id, live),
            HikArmingSummaryEvent(coordinator, entry.entry_id, live),
        ]
        entities.extend(
            track_zone_entities(
                coordinator,
                entry,
                dr.async_get(hass),
                async_add_entities,
                zone_events,
            )
        )
        async_add_entities(entities)


class _LiveEvent(EventEntity):
    """Subscribe for this entity's lifetime and publish only matching reports."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:alarm-light-outline"
    _attr_event_types = [EVENT_ZONE_ALARM_TAMPER]
    _zone_id: int | None = None

    def __init__(self, live: LiveStream) -> None:
        self._live = live
        self._sequence = 0

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._live.listen_event(self._receive))

    @callback
    def _receive(
        self, event_type: str, details: Mapping[str, int | str] | None = None
    ) -> None:
        if event_type not in self.event_types:
            return
        zone_id = (
            _exact_non_negative_int(details.get("zone_id"))
            if isinstance(details, Mapping) else None
        )
        if self._zone_id is not None and zone_id != self._zone_id:
            return
        # HA timestamps events to milliseconds. Distinguish two different
        # records even when one network read delivers both in the same ms.
        self._sequence += 1
        attributes: dict[str, int | str] = {"sequence": self._sequence}
        if isinstance(details, Mapping):
            area_id = _exact_non_negative_int(details.get("area_id"))
            if area_id is not None:
                attributes["area_id"] = area_id
            if event_type == EVENT_ZONE_ALARM_TAMPER:
                if zone_id is not None:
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


class HikPanelEvent(_LiveEvent):
    """Expose the observed category, sequence number, and validated event metadata."""

    _attr_translation_key = "panel_event"
    _attr_event_types = list(LiveStream.event_types)

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str, live: LiveStream
    ) -> None:
        super().__init__(live)
        self._attr_unique_id = f"{entry_id}-panel-event"
        self.entity_id = build_entity_id(EVENT_DOMAIN, coordinator.device_name, "panel_event")
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(coordinator.mac))})


class HikLastZoneAlarmEvent(_LiveEvent):
    """Expose the latest zone alarm/tamper event on the hub, even if unresolved."""

    _attr_translation_key = "last_zone_alarm"

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str, live: LiveStream
    ) -> None:
        super().__init__(live)
        self._attr_unique_id = f"{entry_id}-last-zone-alarm"
        self.entity_id = build_entity_id(EVENT_DOMAIN, coordinator.device_name, "last_zone_alarm")
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(coordinator.mac))})


class HikZoneAlarmEvent(_LiveEvent):
    """Expose zone alarm/tamper events for one resolved zone ID on its zone device."""

    _attr_translation_key = "zone_alarm_event"

    def __init__(
        self,
        coordinator: HikAxProDataUpdateCoordinator,
        zone: Zone,
        entry_id: str,
        live: LiveStream,
    ) -> None:
        zone_id = _exact_non_negative_int(zone.id)
        if zone_id is None:
            raise ValueError("Zone ID must be a non-negative integer")
        self._zone_id = zone_id
        super().__init__(live)
        self._attr_unique_id = f"{entry_id}-zone-alarm-event-{zone_id}"
        self.entity_id = build_entity_id(
            EVENT_DOMAIN, coordinator.device_name, "zone_alarm_event", zone_id
        )
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{entry_id}-{zone_id}")})


class HikArmingSummaryEvent(EventEntity):
    """Publish one hub summary per burst of live arm/disarm area reports."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:shield-outline"
    _attr_translation_key = "arming_summary"
    _attr_event_types = list(CID_DIRECTIONS)

    def __init__(
        self, coordinator: HikAxProDataUpdateCoordinator, entry_id: str, live: LiveStream
    ) -> None:
        self._live = live
        self._sequence = 0
        self._last_status: str = live.status
        self._last_connections: int | None = self._stream_connections()
        self._summary = ArmingSummaryAggregator(self._publish, self._get_loop)
        self._attr_unique_id = f"{entry_id}-arming-summary"
        self.entity_id = build_entity_id(
            EVENT_DOMAIN, coordinator.device_name, "arming_summary"
        )
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, str(coordinator.mac))})

    def _get_loop(self) -> asyncio.AbstractEventLoop | None:
        hass = getattr(self, "hass", None)
        if hass is not None:
            loop = getattr(hass, "loop", None)
            if loop is not None:
                return loop
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            return None

    def _stream_connections(self) -> int | None:
        snapshot = getattr(self._live, "snapshot", None)
        if not callable(snapshot):
            return None
        value = snapshot().get("connections")
        return value if type(value) is int and value >= 0 else None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._last_status = self._live.status
        self._last_connections = self._stream_connections()
        unsub_event = self._live.listen_event(self._receive)
        unsub_status = self._live.listen(self._on_stream_status)

        @callback
        def _cleanup() -> None:
            unsub_event()
            unsub_status()
            self._summary.close()

        self.async_on_remove(_cleanup)

    @callback
    def _receive(
        self, event_type: str, details: Mapping[str, int | str] | None = None
    ) -> None:
        if event_type != EVENT_ARM_AND_DISARM or self._summary.closed:
            return
        if self._live.status == STATUS_STOPPED:
            self._summary.cancel()
            return
        self._summary.handle_report(details)

    @callback
    def _on_stream_status(self) -> None:
        if self._summary.closed:
            return
        prev_status = self._last_status
        prev_connections = self._last_connections
        status = self._live.status
        connections = self._stream_connections()
        self._last_status = status
        self._last_connections = connections

        if status == STATUS_STOPPED:
            self._summary.cancel()
            return

        if (
            (
                prev_status == STATUS_LISTENING
                and status in _FLUSH_ON_LEAVE_LISTENING_STATUSES
            )
            or (
                status in (STATUS_AUTH_REQUIRED, STATUS_UNSUPPORTED)
                and prev_status != status
            )
            or (
                prev_connections is not None
                and connections is not None
                and connections != prev_connections
            )
        ):
            self._summary.flush()

    @callback
    def _publish(self, summary: ArmingSummary) -> None:
        self._sequence += 1
        self._trigger_event(summary.direction, summary.to_attributes(self._sequence))
        self.async_write_ha_state()
