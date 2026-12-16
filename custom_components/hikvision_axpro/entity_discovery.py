"""Discover entities from coordinator snapshots, scoped to one entry and platform."""

from __future__ import annotations

from collections.abc import Callable, Iterable
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikAxProDataUpdateCoordinator
from .const import DOMAIN
from .diagnostic_values import battery_index
from .host_diagnostics import communication_values
from .model import DetectorType, Zone, zone_device_model

_LOGGER = logging.getLogger(__name__)


def track_zone_entities(
    coordinator: HikAxProDataUpdateCoordinator,
    entry: ConfigEntry,
    registry: dr.DeviceRegistry,
    async_add_entities: AddEntitiesCallback,
    factories: Callable[
        [Zone, DetectorType | None],
        Iterable[tuple[str, Callable[[HikAxProDataUpdateCoordinator, Zone, str], object]]],
    ],
) -> list:
    """Return initial entities and add each newly reported field once on refresh."""
    registered: dict[int, set[str]] = {}

    def collect() -> list:
        additions = []
        zones = getattr(coordinator, "zones", None)
        if not isinstance(zones, dict):
            return additions
        devices = getattr(coordinator, "devices", None)
        for zone in zones.values():
            config = devices.get(zone.id) if isinstance(devices, dict) else None
            detector = (config.detector_type if config else None) or zone.detector_type
            if zone.id not in registered:
                _LOGGER.debug("Adding zone device %s config", "with" if config else "without")
                registry.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={(DOMAIN, f"{entry.entry_id}-{zone.id}")},
                    manufacturer="HikVision" if zone.model is not None else "Unknown",
                    name=config.zone_name if config else zone.name,
                    via_device=(DOMAIN, str(coordinator.mac)),
                    model=zone_device_model(zone.model, detector),
                    sw_version=zone.version,
                )
                registered[zone.id] = set()
            known = registered[zone.id]
            for key, factory in factories(zone, detector):
                if key not in known:
                    additions.append(factory(coordinator, zone, entry.entry_id))
                    known.add(key)
        return additions

    @callback
    def discover() -> None:
        if coordinator.last_update_success and (new := collect()):
            async_add_entities(new)

    initial = collect() if coordinator.last_update_success else []
    entry.async_on_unload(coordinator.async_add_listener(discover))
    return initial


def _diagnostic_inventory(coordinator: HikAxProDataUpdateCoordinator) -> tuple:
    """Track presence only. Normal changes in readings need no new constructors."""
    attributes = (
        "charge", "charge_value", "signal", "status", "temperature", "type",
        "tamper_evident", "is_via_repeater", "abnormal_or_not", "main_power_supply",
    )
    devices = tuple(
        frozenset(
            (number, tuple(getattr(item, name, None) is not None for name in attributes))
            for number, item in group.items()
        )
        for group in (
            coordinator.sirens, coordinator.keypads, coordinator.repeaters, coordinator.extensions
        )
    )
    batteries = frozenset(
        (
            battery_id,
            battery.get("status") is not None,
            battery.get("voltage") is not None,
        )
        for battery_id, battery in battery_index(coordinator.hub_batteries).items()
    )
    links = communication_values(getattr(coordinator, "host_status", None))
    return devices, frozenset(coordinator.remotes), batteries, frozenset(links)


def track_diagnostics(
    coordinator: HikAxProDataUpdateCoordinator,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    *builders: Callable,
) -> list:
    """Discover optional peripherals and hub batteries without rebuilding on every poll."""
    known: set[str] = set()

    def collect() -> list:
        additions = []
        for build in builders:
            for entity in build(coordinator, entry.entry_id):
                if entity.unique_id not in known:
                    known.add(entity.unique_id)
                    additions.append(entity)
        return additions

    inventory = _diagnostic_inventory(coordinator) if coordinator.last_update_success else None

    @callback
    def discover() -> None:
        nonlocal inventory
        if not coordinator.last_update_success:
            return
        current = _diagnostic_inventory(coordinator)
        if current == inventory:
            return
        if new := collect():
            async_add_entities(new)
        inventory = current

    initial = collect() if inventory is not None else []
    entry.async_on_unload(coordinator.async_add_listener(discover))
    return initial
