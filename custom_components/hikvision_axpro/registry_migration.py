"""Migrate name-based registry keys without recreating Home Assistant entities."""

from __future__ import annotations

import logging
import re

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Match only suffixes that shipped in the corresponding entity domain. Old
# prefixes may contain hyphens, a previous panel name, or a colon-delimited MAC.
# Alarm panels and already entry-scoped diagnostics do not need migration.
_SUFFIXES = {
    "sensor": re.compile(
        r"-(?:host-status|hub-battery(?:-status|-voltage)?-[0-9]+"
        r"|(?:temp|humid|battery|charge|signal|status)-[0-9]+"
        r"|(?:keypad|repeater|siren)-[0-9]+-(?:temperature|signal|battery|charge|status)"
        r"|extension-[0-9]+-(?:status|type|charge))\Z"
    ),
    "binary_sensor": re.compile(
        r"-(?:ac-power|(?:magnet(?:-shock|-open|-tilt)?|motion|tamper|bypass|armed"
        r"|alarm|stayaway|isviarepeater|battery-low)-[0-9]+"
        r"|keypad-[0-9]+-(?:tamper|isviarepeater|online|battery-low)"
        r"|repeater-[0-9]+-(?:tamper|online|mains|battery-low)"
        r"|extension-[0-9]+-(?:tamper|online|battery-low)"
        r"|siren-[0-9]+-(?:tamper|isviarepeater|abnormal|mains|sounding|battery-low))\Z"
    ),
    "switch": re.compile(r"-(?:relay|siren-control)-[0-9]+\Z"),
    "button": re.compile(r"-one-key-alarm(?:-clear)?\Z"),
}


_OBSOLETE_ZONE_SENSOR = re.compile(
    r"-(?:magnet(?:-shock|-open|-tilt)?|tamper|bypass|armed|alarm|stayaway|isviarepeater|battery-low)-[0-9]+\Z"
)


def is_obsolete_zone_sensor(row: er.RegistryEntry, entry_id: str) -> bool:
    """The manual purge service is separate from the non-destructive upgrade."""
    return (
        row.config_entry_id == entry_id
        and row.platform == DOMAIN
        and row.domain == "sensor"
        and _OBSOLETE_ZONE_SENSOR.search(row.unique_id) is not None
    )


class _AmbiguousDeviceError(Exception):
    """The legacy key alone cannot distinguish a hub from a zone."""


_MAC = re.compile(r"(?:[0-9a-f]{2}[:-]?){5}[0-9a-f]{2}", re.IGNORECASE)


def _target(hass: HomeAssistant, row: er.RegistryEntry, entry_id: str) -> str | None:
    pattern = _SUFFIXES.get(row.domain)
    if pattern is None or not (match := pattern.search(row.unique_id)):
        return None
    suffix = match.group()
    # "Office-hub-battery-1" could also be zone 1 of a panel named
    # "Office-hub". A zone device's existing identifier resolves the ambiguity.
    if suffix.startswith("-hub-battery-") and not suffix.startswith("-hub-battery-voltage-"):
        device = dr.async_get(hass).async_get(row.device_id) if row.device_id else None
        if device is None or entry_id not in device.config_entries:
            raise _AmbiguousDeviceError
        number = suffix.rsplit("-", 1)[1]
        is_zone = (DOMAIN, f"{entry_id}-{number}") in device.identifiers
        is_hub = any(
            domain == DOMAIN and _MAC.fullmatch(identifier)
            for domain, identifier in device.identifiers
        )
        if is_zone == is_hub:
            raise _AmbiguousDeviceError
        if is_zone:
            suffix = "-status-" + number if "-status-" in suffix else "-battery-" + number
    return entry_id + suffix


def migrate_unique_ids(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Preflight the whole entry before updating any rows, including disabled ones."""
    registry = er.async_get(hass)
    pending: dict[tuple[str, str], str] = {}
    for row in er.async_entries_for_config_entry(registry, entry.entry_id):
        if row.platform != DOMAIN or row.config_entry_id != entry.entry_id:
            continue
        try:
            target = _target(hass, row, entry.entry_id)
        except _AmbiguousDeviceError:
            _LOGGER.error(
                "Cannot determine whether %s belongs to a zone or the hub. "
                "Check its device registry link before retrying",
                row.entity_id,
            )
            return False
        if target is None or target == row.unique_id:
            continue
        key = (row.domain, target)
        owner = pending.get(key) or registry.async_get_entity_id(row.domain, DOMAIN, target)
        if owner is not None:
            _LOGGER.error(
                "Cannot migrate %s and %s to the same registry key. "
                "Check duplicate AX Pro entities before retrying",
                row.entity_id, owner,
            )
            return False
        pending[key] = row.entity_id

    # No awaits between checking and applying. A failed write leaves the
    # config version unchanged. A retry skips already completed rows.
    for (_, target), entity_id in pending.items():
        registry.async_update_entity(entity_id, new_unique_id=target)
    return True
