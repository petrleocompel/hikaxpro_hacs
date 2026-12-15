"""Registry upgrade tests with no credentials, network or platform setup."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from .ha_platforms import load_platforms

component = load_platforms().coordinator
DOMAIN = component.DOMAIN


class Registry:
    """Track in-place writes, enforcing HA's domain/platform/key uniqueness."""

    def __init__(self):
        self.rows = {}
        self.updates = []

    def add(self, entity_id, unique_id, *, entry="entry-a", platform=DOMAIN, device=None):
        row = SimpleNamespace(
            domain=entity_id.split(".")[0], platform=platform, entity_id=entity_id,
            config_entry_id=entry, unique_id=unique_id, device_id=device,
            name="Personal label", disabled_by="user", area_id="office",
        )
        self.rows[entity_id] = row
        return row

    def async_get_entity_id(self, domain, platform, unique_id):
        return next((
            row.entity_id for row in self.rows.values()
            if (row.domain, row.platform, row.unique_id) == (domain, platform, unique_id)
        ), None)

    def async_update_entity(self, entity_id, *, new_unique_id):
        row = self.rows[entity_id]
        assert self.async_get_entity_id(row.domain, row.platform, new_unique_id) is None
        self.updates.append(entity_id)
        row.unique_id = new_unique_id


@pytest.fixture
def env():
    registry = Registry()
    entry = SimpleNamespace(entry_id="entry-a", domain=DOMAIN, version=1, minor_version=1)
    hass = SimpleNamespace(config_entries=Mock())

    def update_entry(target, *, version, minor_version):
        assert target is entry
        target.version, target.minor_version = version, minor_version

    hass.config_entries.async_update_entry.side_effect = update_entry
    devices = {
        "foreign": SimpleNamespace(config_entries={"entry-b"}, identifiers={(DOMAIN, "aabbccddeeff")}),
        "unrelated": SimpleNamespace(config_entries={"entry-a"}, identifiers={(DOMAIN, "entry-a-1")}),
        "zone": SimpleNamespace(config_entries={"entry-a"}, identifiers={(DOMAIN, "entry-a-0")}),
        "hub": SimpleNamespace(config_entries={"entry-a"}, identifiers={(DOMAIN, "00:11:22:33:44:55")}),
    }
    # Include unrelated rows to check the ownership guard independently.
    with (
        patch.object(component.er, "async_get", return_value=registry),
        patch.object(component.er, "async_entries_for_config_entry",
                     return_value=registry.rows.values()),
        patch.object(component.registry_migration.dr, "async_get",
                     return_value=SimpleNamespace(async_get=devices.get)),
    ):
        yield registry, entry, hass


def migrate(hass, entry):
    return asyncio.run(component.async_migrate_entry(hass, entry))


@pytest.mark.parametrize(("domain", "suffixes"), [
    ("sensor", "temp-0 humid-1 battery-3 charge-1 signal-0 status-2 host-status "
     "hub-battery-0 hub-battery-status-1 hub-battery-voltage-2 keypad-1-battery "
     "repeater-3-signal extension-4-type siren-1-temperature"),
    ("binary_sensor", "magnet-1 magnet-shock-2 magnet-open-3 magnet-tilt-4 motion-5 "
     "tamper-0 bypass-6 armed-7 alarm-1 stayaway-2 isviarepeater-0 battery-low-0 "
     "ac-power keypad-1-isviarepeater repeater-3-mains extension-4-online "
     "siren-2-sounding siren-2-abnormal siren-3-battery-low"),
    ("switch", "relay-1 siren-control-2"),
    ("button", "one-key-alarm one-key-alarm-clear"),
])
def test_migrate_known_suffixes_without_renaming(env, domain, suffixes):
    registry, entry, hass = env
    for i, suffix in enumerate(suffixes.split()):
        old_prefix = "00:11:22:33:44:55" if i % 2 else "My-Old-AX PRO"
        registry.add(f"{domain}.custom_{i}", f"{old_prefix}-{suffix}", device="hub")
    before = {key: vars(row).copy() for key, row in registry.rows.items()}
    assert migrate(hass, entry)
    assert entry.version == 2
    for i, suffix in enumerate(suffixes.split()):
        key = f"{domain}.custom_{i}"
        assert vars(registry.rows[key]) == {**before[key], "unique_id": f"entry-a-{suffix}"}
    assert migrate(hass, entry)
    assert len(registry.updates) == len(before)
    hass.config_entries.async_update_entry.assert_called_once()


def test_unchanged_ids_and_cross_entry_ownership(env):
    registry, entry, hass = env
    registry.add("alarm_control_panel.hub", "00:11:22:33:44:55")
    registry.add("alarm_control_panel.area", "subsys-00:11:22:33:44:551")
    registry.add("binary_sensor.fob", "entry-a-remote-1-battery-low")
    registry.add("binary_sensor.host", "entry-a-host-tamper")
    registry.add("sensor.host", "entry-a-host-fault-count")
    registry.add("sensor.unrelated", "Legacy-custom-field-1")
    registry.add("sensor.already", "entry-a-temp-0")
    registry.add("sensor.old_binary", "Panel-armed-1")
    registry.add("sensor.another", "Other-temp-0", platform="different")
    registry.add("sensor.second", "Office-temp-0", entry="entry-b")
    assert migrate(hass, entry)
    assert not registry.updates
    entry.entry_id, entry.version = "entry-b", 1
    assert migrate(hass, entry)
    assert registry.updates == ["sensor.second"]
    assert registry.rows["sensor.second"].unique_id == "entry-b-temp-0"


def test_device_disambiguates_panel_names_ending_in_hub(env):
    registry, entry, hass = env
    zone = registry.add("sensor.zone", "Office-hub-battery-0", device="zone")
    status = registry.add("sensor.status", "Office-hub-battery-status-0", device="zone")
    hub = registry.add("sensor.hub", "Office-hub-hub-battery-0", device="hub")
    assert migrate(hass, entry)
    assert zone.unique_id == "entry-a-battery-0"
    assert status.unique_id == "entry-a-status-0"
    assert hub.unique_id == "entry-a-hub-battery-0"


@pytest.mark.parametrize("device", [None, "missing", "foreign", "unrelated"])
@pytest.mark.parametrize("suffix", ["hub-battery-0", "hub-battery-status-0"])
def test_ambiguous_device_stops_before_writing(env, device, suffix, caplog):
    registry, entry, hass = env
    registry.add("sensor.first", "Old-temp-0")
    row = registry.add("sensor.custom", f"Office-{suffix}", device=device)
    assert not migrate(hass, entry)
    assert entry.version == 1
    assert not registry.updates
    hass.config_entries.async_update_entry.assert_not_called()
    assert "sensor.custom" in caplog.text and "Office" not in caplog.text
    # The original rows are still available after restoring the device link.
    row.device_id = "zone"
    assert migrate(hass, entry)
    assert row.unique_id == ("entry-a-status-0" if "status" in suffix else "entry-a-battery-0")
    assert registry.updates == ["sensor.first", "sensor.custom"]


def test_voltage_suffix_is_unambiguous_without_a_device(env):
    registry, entry, hass = env
    row = registry.add("sensor.voltage", "Office-hub-battery-voltage-0")
    assert migrate(hass, entry)
    assert row.unique_id == "entry-a-hub-battery-voltage-0"


@pytest.mark.parametrize(("prefix", "owner"), [
    ("Earlier", "entry-a"), ("entry-a", "entry-a"), ("entry-a", "entry-b"),
])
def test_conflict_prevents_all_writes_and_version_change(env, prefix, owner):
    registry, entry, hass = env
    registry.add("sensor.ok", "Old-host-status")
    registry.add("switch.first", "Old-relay-1")
    registry.add("switch.duplicate", f"{prefix}-relay-1", entry=owner)
    assert not migrate(hass, entry)
    assert registry.updates == []
    hass.config_entries.async_update_entry.assert_not_called()
    assert entry.version == 1


def test_retries_after_interrupted_write(env):
    registry, entry, hass = env
    registry.add("sensor.first", "Old-temp-1")
    registry.add("sensor.second", "Old-temp-2")
    update = registry.async_update_entity

    def fail_second(entity_id, **kwargs):
        if entity_id == "sensor.second":
            raise RuntimeError("interrupted")
        update(entity_id, **kwargs)

    with patch.object(registry, "async_update_entity", side_effect=fail_second):
        with pytest.raises(RuntimeError, match="interrupted"):
            migrate(hass, entry)
    assert entry.version == 1
    assert migrate(hass, entry)
    assert registry.updates == ["sensor.first", "sensor.second"]
    assert entry.version == 2


def test_refuse_future_schema(env):
    registry, entry, hass = env
    entry.version = 3
    assert not migrate(hass, entry)
    assert not registry.updates
    hass.config_entries.async_update_entry.assert_not_called()


def test_invalid_slug_repair_only_touches_owned_rows_and_avoids_collisions(env):
    registry, entry, hass = env
    registry.add("sensor.AX-Panel", "legacy")
    registry.add("sensor.other-Entry", "foreign", entry="entry-b")
    registry.add("sensor.other-Platform", "foreign", platform="other")
    registry.add("sensor.ax_panel", "existing")
    registry.add("sensor.ax_panel_2", "existing2")
    registry.async_get = registry.rows.get
    with patch.object(registry, "async_update_entity") as update:
        component.migrate_invalid_entity_ids(hass, entry)
    update.assert_called_once_with("sensor.AX-Panel", new_entity_id="sensor.ax_panel_3")


def test_saved_schema_with_old_rows_is_repaired_before_connection(env):
    registry, entry, hass = env
    entry.version = 2
    row = registry.add("binary_sensor.door", "Old-armed-0")
    # Stop setup at creation of the API client, before any connection.
    entry.data = {key: "synthetic" for key in (
        component.CONF_HOST, component.CONF_USERNAME, component.CONF_PASSWORD,
        component.CONF_ENABLED, component.ATTR_CODE_FORMAT, component.CONF_CODE,
        component.USE_CODE_ARMING,
    )}
    with (
        patch.object(component.hikaxpro, "USER_LEVEL_ADMIN_OPERATOR", 0, create=True),
        patch.object(component.hikaxpro, "HikAxPro", side_effect=RuntimeError("stop")),
        pytest.raises(RuntimeError, match="stop"),
    ):
        asyncio.run(component.async_setup_entry(hass, entry))
    assert row.unique_id == "entry-a-armed-0"
    assert registry.updates == ["binary_sensor.door"]

    registry.add("binary_sensor.duplicate", "Old-armed-0")
    with pytest.raises(component.ConfigEntryError) as error:
        asyncio.run(component.async_setup_entry(hass, entry))
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "registry_migration_failed"
    assert registry.updates == ["binary_sensor.door"]


def test_runtime_entity_keys_match_the_migrated_rows(env):
    from .test_v4_identity import MAC_A, _coordinator, _entities

    registry, entry, hass = env
    expected = {}
    for entity in _entities(_coordinator(MAC_A), entry.entry_id):
        suffix = entity.unique_id.removeprefix(entry.entry_id + "-")
        scoped = suffix in {"host-tamper", "host-fault-count", "remote-0-battery-low"}
        legacy = entity.unique_id if scoped else f"Former-panel-{suffix}"
        registry.add(entity.entity_id, legacy, device="hub" if suffix.startswith("hub-") else None)
        expected[entity.entity_id] = entity.unique_id
    assert migrate(hass, entry)
    assert {key: row.unique_id for key, row in registry.rows.items()} == expected
    assert len(registry.updates) == len(expected) - 3
