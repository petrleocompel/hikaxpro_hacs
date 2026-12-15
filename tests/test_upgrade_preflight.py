"""Read-only preflight on synthetic and HA-generated storage files."""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from custom_components.hikvision_axpro.const import DOMAIN
from tools.check_v4_registry import check
from tools.check_v4_upgrade import inspect_copy, main


def _entity(name, uid, entry="private-a", **fields):
    return {
        "entity_id": f"sensor.private_{name}", "platform": DOMAIN,
        "unique_id": uid, "config_entry_id": entry, **fields,
    }


def _write(folder, rows, devices=()):
    for key, collection, items in (
        ("core.entity_registry", "entities", rows),
        ("core.device_registry", "devices", devices),
    ):
        (folder / key).write_text(json.dumps({
            "key": key, "version": 1, "data": {collection: items},
        }))


def _run(folder, capsys, code):
    assert main([str(folder)]) == code
    out, err = capsys.readouterr()
    assert not err and "private" not in out
    return json.loads(out)


def test_separate_entries_read_only_and_anonymous(tmp_path, capsys, caplog):
    _write(tmp_path, [
        _entity("unchanged", "private-a-temp-0"),
        _entity("disabled", "private-old-hub-battery-0", device_id="private-device", disabled_by="user"),
        _entity("alarm", "private-old-host-status", "private-b"),
        _entity("other", "private-b-host-status", platform="unrelated"),
    ], [{
        "id": "private-device", "config_entries": ["private-a"],
        "identifiers": [[DOMAIN, "private-a-0"]],
    }])
    secret = tmp_path / "core.config_entries"
    secret.write_text("private credentials")
    before = {path: path.read_bytes() for path in tmp_path.iterdir()}
    real_open = Path.open
    opened = []

    def spy(path, mode="r", *args, **kwargs):
        opened.append((path.name, mode))
        return real_open(path, mode, *args, **kwargs)

    with patch.object(Path, "open", spy):
        report = _run(tmp_path, capsys, 0)
    assert sorted(opened) == [("core.device_registry", "rb"), ("core.entity_registry", "rb")]
    assert report == {
        "status": "clear", "entries": 2, "rows": 3, "would_update": 2,
        "unchanged": 1, "blocked_rows": 0, "disabled_rows": 1, "invalid_object_ids": 0,
        "blocked_entries_by_reason": {"ambiguous_device": 0, "duplicate_target": 0},
    }
    assert {path: path.read_bytes() for path in tmp_path.iterdir()} == before
    assert "private" not in caplog.text


def test_preflight_stops_each_conflicting_entry_before_first_write(tmp_path, capsys, caplog):
    rows = [
        _entity("first", "private-old-temp-0"),
        _entity("collision", "private-older-temp-0"),
        _entity("missing", "private-old-hub-battery-0", "private-b"),
        _entity("valid", "private-host-status", "private-c"),
    ]
    _write(tmp_path, rows)
    report = _run(tmp_path, capsys, 1)
    assert report["blocked_entries_by_reason"] == {"ambiguous_device": 1, "duplicate_target": 1}
    assert report["blocked_rows"] == 3 and report["would_update"] == 1
    assert "private" not in caplog.text


def test_other_entry_can_already_own_target(tmp_path, capsys):
    _write(tmp_path, [
        _entity("legacy", "private-name-temp-1"),
        _entity("owner", "private-a-temp-1", "private-b"),
    ])
    report = _run(tmp_path, capsys, 1)
    assert report["blocked_entries_by_reason"]["duplicate_target"] == 1


@pytest.mark.parametrize("bad", [
    b"private-broken", b"[]", b'{"key":"private"}', b'{"key":"core.entity_registry","version":2}',
    b"[" * 2000, b"\xff\xfe\xff",
])
def test_bad_files_do_not_print_values_or_paths(tmp_path, capsys, bad):
    folder = tmp_path / "private-path"
    folder.mkdir()
    _write(folder, [])
    assert _run(folder, capsys, 2)["status"] == "no_entries"
    entities = folder / "core.entity_registry"
    entities.write_bytes(bad)
    assert _run(folder, capsys, 2) == {"status": "invalid_registry"}
    entities.unlink()
    assert _run(folder, capsys, 2) == {"status": "invalid_registry"}


def test_preflight_matches_registry_upgrade_and_restart(tmp_path):
    folder = tmp_path / "instance"
    folder.mkdir()
    backup = tmp_path / "original"
    asyncio.run(check(folder, backup))
    before = inspect_copy(backup / ".storage")
    after = inspect_copy(folder / ".storage")
    assert before["status"] == after["status"] == "clear"
    assert before["entries"] == after["entries"] == 2
    assert before["rows"] == 17 and before["disabled_rows"] == 2
    assert before["would_update"] == 11
    assert after["would_update"] == 0 and after["unchanged"] == 18


@pytest.mark.parametrize(("minor", "mapping", "expected"), [
    (8, {"private-b": [None]}, "clear"),
    (9, {"private-b": [None]}, "blocked"),
    (12, {"private-b": [None]}, "blocked"),
    (12, {"private-a": [None], "private-b": ["private-subentry"]}, "clear"),
    (12, {}, "blocked"),
    (12, None, "invalid_registry"),
    (12, {"private-a": "wrong"}, "invalid_registry"),
])
def test_device_registry_ownership_tracks_ha_storage_version(tmp_path, capsys, minor, mapping, expected):
    _write(tmp_path, [
        _entity("battery", "private-hub-battery-1", device_id="private-device"),
    ], [{
        "id": "private-device", "config_entries": ["private-a"],
        "config_entries_subentries": mapping,
        "identifiers": [[DOMAIN, "00:11:22:33:44:55"]],
    }])
    path = tmp_path / "core.device_registry"
    doc = json.loads(path.read_text())
    doc["minor_version"] = minor
    path.write_text(json.dumps(doc))
    report = _run(tmp_path, capsys, {"clear": 0, "blocked": 1, "invalid_registry": 2}[expected])
    assert report["status"] == expected
    if expected == "blocked":
        assert report["blocked_entries_by_reason"]["ambiguous_device"] == 1
        assert report["would_update"] == 0


def test_conflicting_owner_matches_ha_loaded_devices(tmp_path):
    """Feed the same synthetic snapshot to the CLI and the actual HA loader."""
    from custom_components.hikvision_axpro import async_migrate_entry
    from tools.check_v4_registry import _load

    instance, backup = tmp_path / "instance", tmp_path / "backup"
    instance.mkdir()
    original, entry_id, examples = asyncio.run(check(instance, backup))
    peer = next(row.config_entry_id for row, _, _ in examples if row.config_entry_id != entry_id)
    storage = backup / ".storage"
    path = storage / "core.device_registry"
    registry = json.loads(path.read_text())
    zone = next(d for d in registry["data"]["devices"] if d["id"] == original.device_id)
    assert zone["config_entries"] == [entry_id]
    zone["config_entries_subentries"] = {peer: [None]}
    path.write_text(json.dumps(registry))
    report = inspect_copy(storage)
    assert report["blocked_entries_by_reason"]["ambiguous_device"] == 1

    async def verify():
        hass, devices, entities = await _load(backup)
        try:
            assert devices.async_get(original.device_id).config_entries == {peer}
            entry = hass.config_entries.async_get_entry(entry_id)
            assert not await async_migrate_entry(hass, entry)
            assert entry.version == 1
            assert entities.async_get(original.entity_id).unique_id == original.unique_id
        finally:
            await hass.async_stop(force=True)

    asyncio.run(verify())
