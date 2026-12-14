"""Zone Armed diagnostic: lock polarity, missing data, and availability.

Synthetic coordinator snapshots only. No panel, network, or alarm commands.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from .ha_platforms import load_platforms

binary_sensor = load_platforms().binary


def _zone(zone_id: int, armed: bool) -> Any:
    return binary_sensor.Zone.from_dict(
        {"id": zone_id, "name": "Office Door", "status": "online", "armed": armed}
    )


def _coordinator(
    zones: dict[int, Any] | None,
    *,
    last_update_success: bool,
) -> SimpleNamespace:
    return SimpleNamespace(
        device_name="AX Hub",
        zones=zones,
        last_update_success=last_update_success,
    )


def _entity(zone: Any, coordinator: SimpleNamespace) -> Any:
    entity = binary_sensor.HikArmedInfo(coordinator, zone, "entry")
    entity.published = []
    entity.async_write_ha_state = lambda: entity.published.append((entity.is_on, entity.available))
    return entity


def test_id_zero_lock_polarity_leaves_raw_armed_unchanged() -> None:
    """Armed is Locked (off); disarmed is Unlocked (on). Zone id 0 is real."""
    zone = _zone(0, True)
    coordinator = _coordinator({0: zone}, last_update_success=True)
    entity = _entity(zone, coordinator)

    assert entity._attr_unique_id == "AX Hub-armed-0"
    assert entity.entity_id == "binary_sensor.ax_hub_armed_0"
    assert entity._attr_device_class == binary_sensor.BinarySensorDeviceClass.LOCK

    assert entity.is_on is False
    assert entity.available is True
    assert zone.armed is True

    zone.armed = False
    assert entity.is_on is True
    assert entity.available is True
    assert zone.armed is False

    replaced = _zone(0, True)
    coordinator.zones = {0: replaced}
    entity._handle_coordinator_update()
    assert entity.is_on is False
    assert entity.available is True
    assert entity.published == [(False, True)]
    assert replaced.armed is True


def test_missing_or_nonboolean_armed_is_unknown_without_keyerror() -> None:
    """Empty, absent, other-zone, and non-boolean snapshots stay unknown."""
    zone = _zone(0, True)
    other = _zone(5, False)
    coordinator = _coordinator({0: zone}, last_update_success=True)
    entity = _entity(zone, coordinator)

    for zones in (None, {}, {5: other}):
        coordinator.zones = zones
        entity._handle_coordinator_update()
        assert entity.is_on is None
        assert entity.available is False

    for armed in (None, "true", 1, 0):
        coordinator.zones = {0: SimpleNamespace(id=0, armed=armed)}
        assert entity.is_on is None
        assert entity.available is False

    coordinator.zones = {0: SimpleNamespace(id=0, name="Office Door")}
    entity._handle_coordinator_update()
    assert entity.is_on is None
    assert entity.available is False
    assert zone.armed is True


def test_availability_initial_read_failure_and_recovery() -> None:
    """available follows last_update_success and comes back with the snapshot."""
    zone = _zone(0, False)
    coordinator = _coordinator(None, last_update_success=False)
    entity = _entity(zone, coordinator)

    assert entity.is_on is None
    assert entity.available is False

    coordinator.zones = {0: zone}
    coordinator.last_update_success = True
    assert entity.is_on is True
    assert entity.available is True
    entity._handle_coordinator_update()
    assert entity.published[-1] == (True, True)

    coordinator.last_update_success = False
    assert entity.is_on is True
    assert entity.available is False
    entity._handle_coordinator_update()
    assert entity.published[-1] == (True, False)

    coordinator.zones = {}
    coordinator.last_update_success = True
    assert entity.is_on is None
    assert entity.available is False

    coordinator.zones = {0: zone}
    assert entity.is_on is True
    assert entity.available is True
    entity._handle_coordinator_update()
    assert entity.published[-1] == (True, True)
    assert zone.armed is False
