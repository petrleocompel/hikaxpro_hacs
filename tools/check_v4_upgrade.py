"""Check copied Home Assistant registries before an AX Pro v4 upgrade.

Usage: python -B -m tools.check_v4_upgrade DIRECTORY
Only core.entity_registry and core.device_registry are read. Keep them private.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

from tools.check_offline import block_network

_LIMIT = 64 * 1024 * 1024


def _rows(folder: Path, key: str, collection: str) -> tuple[int | None, list[dict]]:
    path = folder / key
    if path.is_symlink() or not path.is_file():
        raise ValueError
    with path.open("rb") as stream:
        raw = stream.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise ValueError
    document = json.loads(raw)
    if document["key"] != key or type(document["version"]) is not int or document["version"] != 1:
        raise ValueError
    minor = document.get("minor_version")
    if "minor_version" in document and (type(minor) is not int or minor < 0):
        raise ValueError
    rows = document["data"][collection]
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError
    return minor, rows


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


def _device_entries(row: dict, minor: int | None) -> set[str]:
    """Mirror HA device storage migration and active-device loading."""
    # HA migrates pre-1.9 records from the list. Newer loaders use mapping
    # keys, even if a redundant config_entries list disagrees with them.
    if (minor is not None and minor < 9) or (
        minor is None and "config_entries_subentries" not in row
    ):
        entries = row["config_entries"]
        if not isinstance(entries, list):
            raise ValueError
        return {_text(item) for item in entries}
    mapping = row["config_entries_subentries"]
    if not isinstance(mapping, dict):
        raise ValueError
    for subentries in mapping.values():
        if not isinstance(subentries, list):
            raise ValueError
        for item in subentries:
            if item is not None:
                _text(item)
    return {_text(item) for item in mapping}


def _devices(folder: Path) -> dict:
    devices = {}
    minor, rows = _rows(folder, "core.device_registry", "devices")
    for row in rows:
        device_id = _text(row["id"])
        ids = row["identifiers"]
        if device_id in devices or not isinstance(ids, list):
            raise ValueError
        if not all(isinstance(pair, list) and len(pair) == 2 for pair in ids):
            raise ValueError
        devices[device_id] = SimpleNamespace(
            config_entries=_device_entries(row, minor),
            identifiers={(_text(domain), _text(identifier)) for domain, identifier in ids},
        )
    return devices


def inspect_copy(folder: Path) -> dict:
    """Run the same planner as setup. Return only counts and fixed labels."""
    from custom_components.hikvision_axpro.const import DOMAIN
    from custom_components.hikvision_axpro.entity_id import has_invalid_object_id_chars
    from custom_components.hikvision_axpro.registry_migration import (
        MigrationConflict, plan_unique_ids,
    )

    devices = _devices(folder)
    groups = {}
    owners = {}
    seen = set()
    disabled = invalid = 0
    _, entities = _rows(folder, "core.entity_registry", "entities")
    for row in entities:
        if _text(row["platform"]) != DOMAIN:
            continue
        entity_id = _text(row["entity_id"])
        domain, _, name = entity_id.partition(".")
        if not domain or not name or entity_id in seen:
            raise ValueError
        seen.add(entity_id)
        entry = _text(row["config_entry_id"])
        uid = _text(row["unique_id"])
        device_id = row.get("device_id")
        if device_id is not None:
            _text(device_id)
        key = (domain, DOMAIN, uid)
        if key in owners:
            raise ValueError
        owners[key] = entity_id
        groups.setdefault(entry, []).append(SimpleNamespace(
            entity_id=entity_id, domain=domain, config_entry_id=entry,
            platform=DOMAIN, unique_id=uid, device_id=device_id,
        ))
        disabled += row.get("disabled_by") is not None
        invalid += has_invalid_object_id_chars(entity_id)

    blockers = {"ambiguous_device": 0, "duplicate_target": 0}
    updates = blocked_rows = 0
    for entry, rows in groups.items():
        try:
            plan = plan_unique_ids(
                entry, rows, devices.get,
                lambda domain, platform, uid: owners.get((domain, platform, uid)),
            )
        except MigrationConflict as conflict:
            blockers[conflict.reason] += 1
            blocked_rows += len(rows)
        else:
            updates += len(plan)
    return {
        "status": "blocked" if blocked_rows else "clear" if groups else "no_entries",
        "entries": len(groups), "rows": len(seen), "disabled_rows": disabled,
        "invalid_object_ids": invalid, "would_update": updates,
        "unchanged": len(seen) - updates - blocked_rows,
        "blocked_rows": blocked_rows, "blocked_entries_by_reason": blockers,
    }


def main(args: list[str]) -> int:
    if len(args) != 1 or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args in (["-h"], ["--help"]) else 2
    try:
        report = inspect_copy(Path(args[0]))
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        print('{"status": "invalid_registry"}')
        return 2
    print(json.dumps(report, sort_keys=True))
    return {"clear": 0, "blocked": 1, "no_entries": 2}[report["status"]]


if __name__ == "__main__":
    blocked = block_network()
    code = main(sys.argv[1:])
    sys.exit(2 if blocked else code)
