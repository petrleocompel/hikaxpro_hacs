"""Run from the repository root with python -m tools.check_v4_registry.

Use a disposable, offline Home Assistant instance. This exercises the real
registries without loading the integration's network setup or HA services.
"""

import asyncio
from pathlib import Path
import shutil
import sys
import tempfile
from importlib.metadata import version
from types import SimpleNamespace
from unittest.mock import patch


def _offline(event, _args):
    if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo"}:
        raise AssertionError("This registry check is offline")


async def _load(folder: Path):
    from homeassistant.config_entries import ConfigEntries
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    hass = HomeAssistant(str(folder))
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    await dr.async_load(hass)
    await er.async_load(hass)
    return hass, dr.async_get(hass), er.async_get(hass)


def _legacy_rows(devices, registry, entries, domain):
    """Representative 3.x devices. The two entries share display names and IDs."""
    rows = []
    for index, (entry, zone) in enumerate(entries):
        prefix = f"Former-{index}"
        mac = f"00:11:22:33:44:{55 + index}"
        hub = devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(domain, mac)}
        )
        def child(kind, number):
            return devices.async_get_or_create(
                config_entry_id=entry.entry_id, via_device=(domain, mac),
                identifiers={(domain, f"{entry.entry_id}-{kind}-{number}")},
            )

        remote = child("remote", 1)
        cases = [
            ("alarm_control_panel", mac, mac, hub),
            ("alarm_control_panel", f"subsys-{mac}1", f"subsys-{mac}1", hub),
            ("binary_sensor", f"{entry.entry_id}-remote-1-battery-low",
             f"{entry.entry_id}-remote-1-battery-low", remote),
            ("sensor", f"{prefix}-host-status", f"{entry.entry_id}-host-status", hub),
            ("binary_sensor", f"{mac}-tamper-0", f"{entry.entry_id}-tamper-0", zone),
            ("button", f"{prefix}-one-key-alarm", f"{entry.entry_id}-one-key-alarm", hub),
        ]
        if index:
            cases.extend([
                ("switch", f"{prefix}-relay-2", f"{entry.entry_id}-relay-2", child("relay", 2)),
                ("sensor", f"{prefix}-repeater-1-battery",
                 f"{entry.entry_id}-repeater-1-battery", child("repeater", 1)),
            ])
        for platform, legacy, migrated, device in cases:
            row = registry.async_get_or_create(
                platform, domain, legacy, config_entry=entry,
                suggested_object_id=f"example_{len(rows)}", device_id=device.id,
            )
            rows.append((row, migrated, device.via_device_id))
    return rows


async def check(folder: Path, backup: Path):
    from homeassistant.config_entries import SOURCE_USER, ConfigEntry
    from homeassistant.helpers import entity_registry as er

    from custom_components.hikvision_axpro import async_migrate_entry
    from custom_components.hikvision_axpro.binary_sensor import HikArmedInfo
    from custom_components.hikvision_axpro.config_flow import AxProConfigFlow
    from custom_components.hikvision_axpro.const import DOMAIN
    from custom_components.hikvision_axpro.model import Zone

    hass, devices, registry = await _load(folder)
    entries = []
    for n in range(2):
        entry = ConfigEntry(
            version=1, minor_version=1, domain=DOMAIN, title="AX PRO",
            data={}, options={}, source=SOURCE_USER, unique_id=None,
            discovery_keys={}, subentries_data=[],
        )
        # Register without async_add(), which would run setup against a panel.
        hass.config_entries._entries[entry.entry_id] = entry
        device = devices.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}-0")},
        )
        entries.append((entry, device))

    first, device = entries[0]
    old = registry.async_get_or_create(
        "binary_sensor", DOMAIN, "Former-panel-armed-0", config_entry=first,
        suggested_object_id="custom_door", device_id=device.id,
    )
    old = registry.async_update_entity(
        old.entity_id, name="Custom label", disabled_by=er.RegistryEntryDisabler.USER,
    )
    # This could be the panel battery or zone 0 of a panel named Office-hub.
    orphan = registry.async_get_or_create(
        "sensor", DOMAIN, "Office-hub-battery-0", config_entry=first,
        suggested_object_id="custom_zone_battery", disabled_by=er.RegistryEntryDisabler.USER,
    )
    hub = devices.async_get_or_create(
        config_entry_id=first.entry_id, identifiers={(DOMAIN, "00:11:22:33:44:55")},
    )
    hub_battery = registry.async_get_or_create(
        "sensor", DOMAIN, "Office-hub-hub-battery-0", config_entry=first,
        suggested_object_id="panel_battery", device_id=hub.id,
    )
    with patch("custom_components.hikvision_axpro.registry_migration._LOGGER.error") as error:
        assert not await async_migrate_entry(hass, first)
        error.assert_called_once()
    assert first.version == 1
    assert registry.async_get(old.entity_id).unique_id == old.unique_id
    assert registry.async_get(hub_battery.entity_id).unique_id == hub_battery.unique_id
    registry.async_update_entity(orphan.entity_id, device_id=device.id)
    examples = _legacy_rows(devices, registry, entries, DOMAIN)
    # Flush only this disposable instance, bypassing HA's delayed writes.
    for store in (hass.config_entries, devices, registry):
        await store._store.async_save(store._data_to_save())
    shutil.copytree(folder, backup)
    # A same-name second panel may have no legacy row after a v3 collision.
    assert await async_migrate_entry(hass, first)
    assert first.version == AxProConfigFlow.VERSION == 2
    assert entries[1][0].version == 1
    migrated = registry.async_get(old.entity_id)
    assert migrated and migrated.id == old.id
    assert migrated.name == old.name and migrated.device_id == old.device_id
    assert migrated.disabled_by == old.disabled_by
    assert migrated.unique_id == f"{first.entry_id}-armed-0"
    assert not registry.async_get_entity_id("binary_sensor", DOMAIN, old.unique_id)

    seen = {}
    for entry, device in entries + entries[::-1]:
        assert await async_migrate_entry(hass, entry)
        zone = Zone.from_dict({"id": 0, "name": "Door", "armed": True, "status": "online"})
        coordinator = SimpleNamespace(
            device_name="AX PRO" if entry.entry_id not in seen else "Renamed",
            zones={0: zone}, last_update_success=True,
        )
        entity = HikArmedInfo(coordinator, zone, entry.entry_id)
        row = registry.async_get_or_create(
            "binary_sensor", DOMAIN, entity.unique_id, config_entry=entry,
            suggested_object_id=entity.entity_id.split(".", 1)[1], device_id=device.id,
        )
        assert row.device_id == device.id
        assert row.config_entry_id == entry.entry_id
        assert seen.setdefault(entry.entry_id, row.entity_id) == row.entity_id
    assert len(set(seen.values())) == 2
    assert seen[first.entry_id] == old.entity_id
    assert registry.async_get(old.entity_id).disabled_by == er.RegistryEntryDisabler.USER
    assert len(registry.entities) == 4 + len(examples)
    await hass.async_block_till_done()
    await hass.async_stop(force=True)
    return old, first.entry_id, examples


async def verify_saved(folder: Path, old, entry_id: str, examples, *, upgraded: bool):
    hass, devices, registry = await _load(folder)
    entry = hass.config_entries.async_get_entry(entry_id)
    assert entry.version == (2 if upgraded else 1)
    row = registry.async_get(old.entity_id)
    assert row.id == old.id and row.name == old.name and row.disabled_by == old.disabled_by
    assert row.device_id == old.device_id and devices.async_get(row.device_id)
    assert row.unique_id == (f"{entry_id}-armed-0" if upgraded else old.unique_id)
    zone_battery = registry.async_get("sensor.custom_zone_battery")
    hub_battery = registry.async_get("sensor.panel_battery")
    assert zone_battery.device_id == old.device_id != hub_battery.device_id
    assert zone_battery.disabled_by == old.disabled_by
    prefix = entry_id if upgraded else "Office-hub"
    assert zone_battery.unique_id == f"{prefix}-battery-0"
    assert hub_battery.unique_id == f"{prefix}-hub-battery-0"
    for original, migrated, via in examples:
        row = registry.async_get(original.entity_id)
        assert row.id == original.id and row.config_entry_id == original.config_entry_id
        assert row.unique_id == (migrated if upgraded else original.unique_id)
        assert row.device_id == original.device_id
        assert devices.async_get(row.device_id).via_device_id == via
        assert hass.config_entries.async_get_entry(row.config_entry_id).version == entry.version
    assert len(registry.entities) == (4 if upgraded else 3) + len(examples)
    await hass.async_stop(force=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run this check with assertions enabled")
    sys.addaudithook(_offline)
    with tempfile.TemporaryDirectory() as root:
        folder, backup = Path(root) / "preview", Path(root) / "original"
        folder.mkdir()
        saved = asyncio.run(check(folder, backup))
        asyncio.run(verify_saved(folder, *saved, upgraded=True))
        asyncio.run(verify_saved(backup, *saved, upgraded=False))
    print("Registry migration, restart and backup checks passed on HA", version("homeassistant"))
