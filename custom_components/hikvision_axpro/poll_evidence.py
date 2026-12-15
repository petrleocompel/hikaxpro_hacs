"""Pure freshness-evidence and offline host-reuse helpers for paired polls.

These helpers operate only on raw stored host dictionaries and comparison
labels already computed by :mod:`poll_comparison`. They never perform I/O,
mutate caller payloads, log values, retain state, or substitute host data
into live coordinator updates.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import Any

from .diagnostic_values import (
    binary_reading,
    finite_number,
    nonempty_text,
    percentage,
    strict_bool,
)
from .model import ExDevStatus, RemoteList, output_state
from .poll_comparison import COMPARISON_MATCH, _PERIPHERAL_LISTS

EVIDENCE_SECTIONS: tuple[str, ...] = ("peripherals", "hub_batteries")

SOURCE_HOST = "host"
SOURCE_DIRECT = "direct"
SOURCE_CHOICES: tuple[str, ...] = (SOURCE_HOST, SOURCE_DIRECT)

_PERIPHERAL_KINDS: frozenset[str] = frozenset(_PERIPHERAL_LISTS.values())
_PERIPHERAL_INT_FIELDS: frozenset[str] = frozenset(
    {"temperature", "signal", "chargeValue"}
)


def _remote_charge(value: object) -> bool | None:
    """Validate remote battery charge using the exact remote entity vocabulary."""
    return binary_reading("battery-low", value)


_BATTERY_FIELDS: dict[str, Callable[[object], object]] = {
    "percent": percentage,
    "status": nonempty_text,
    "voltage": finite_number,
}

# Meaningful live readings consumed by HA entities, keyed by ExDevStatus node name.
# Static labels and metadata (name, model, version, seq, type, userNickName, ...)
# and peripheral families without entities (OutputMod, CardReader, Transmitter)
# are intentionally excluded.
_PERIPHERAL_FIELDS: dict[str, dict[str, Callable[[object], object]]] = {
    "Output": {
        "status": output_state,
    },
    "Siren": {
        "status": nonempty_text,
        "tamperEvident": strict_bool,
        "isViaRepeater": strict_bool,
        "abnormalOrNot": strict_bool,
        "mainPowerSupply": strict_bool,
        "charge": nonempty_text,
        "chargeValue": percentage,
        "temperature": finite_number,
        "signal": finite_number,
    },
    "Keypad": {
        "status": nonempty_text,
        "tamperEvident": strict_bool,
        "isViaRepeater": strict_bool,
        "charge": nonempty_text,
        "chargeValue": percentage,
        "temperature": finite_number,
        "signal": finite_number,
    },
    "Repeater": {
        "status": nonempty_text,
        "tamperEvident": strict_bool,
        "mainPowerSupply": strict_bool,
        "charge": nonempty_text,
        "chargeValue": percentage,
        "temperature": finite_number,
        "signal": finite_number,
    },
    "ExtensionModule": {
        "status": nonempty_text,
        "tamperEvident": strict_bool,
        "charge": nonempty_text,
    },
    "Remote": {
        "charge": _remote_charge,
    },
}


def _is_valid_id(value: object) -> bool:
    """Only non-negative ints are valid device IDs (0 is valid; bools are not)."""
    return type(value) is int and value >= 0


def _alarm_host_status(host: Any) -> dict[str, Any] | None:
    """Return the AlarmHostStatus dict from a raw stored host payload."""
    if not isinstance(host, dict):
        return None
    alarm = host.get("AlarmHostStatus")
    return alarm if isinstance(alarm, dict) else None


def _index_wrapped_rows(
    rows: Any, node_key: str
) -> dict[int, dict[str, Any]] | None:
    """Index ``[{node_key: {id: int, ...}}]`` by unique non-negative int ID.

    Returns ``None`` if the container is not a list, any row is malformed,
    any ID is invalid, or any ID is duplicated.
    """
    if not isinstance(rows, list):
        return None
    indexed: dict[int, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            return None
        node = row.get(node_key)
        if not isinstance(node, dict):
            return None
        device_id = node.get("id")
        if not _is_valid_id(device_id) or device_id in indexed:
            return None
        indexed[device_id] = node
    return indexed


def _extract_readings(
    node: Mapping[str, Any],
    specs: Mapping[str, Callable[[object], object]],
) -> dict[str, object]:
    """Extract valid typed entity readings from one device dict."""
    readings: dict[str, object] = {}
    for field, validator in specs.items():
        if field not in node:
            continue
        parsed = validator(node[field])
        if parsed is not None:
            readings[field] = parsed
    return readings


def _validate_node_readings(
    node: Mapping[str, Any],
    specs: Mapping[str, Callable[[object], object]],
    *,
    int_fields: frozenset[str] = frozenset(),
) -> dict[str, object] | None:
    """Require every present entity field to be valid and at least one reading."""
    readings: dict[str, object] = {}
    for field, validator in specs.items():
        if field not in node:
            continue
        raw = node[field]
        if field in int_fields and type(raw) is not int:
            return None
        parsed = validator(raw)
        if parsed is None:
            return None
        readings[field] = parsed
    return readings if readings else None


def _value_changed(previous: object, current: object) -> bool:
    """True only when two valid readings of compatible bool-ness differ."""
    if previous is None or current is None:
        return False
    if isinstance(previous, bool) != isinstance(current, bool):
        return False
    return previous != current


def _battery_readings(host: Any) -> dict[int, dict[str, object]] | None:
    """Extract valid hub battery readings from a nonempty, well-formed host section."""
    alarm = _alarm_host_status(host)
    if alarm is None:
        return None
    indexed = _index_wrapped_rows(alarm.get("BatteryList"), "Battery")
    if not indexed:
        return None
    return {
        battery_id: _extract_readings(node, _BATTERY_FIELDS)
        for battery_id, node in indexed.items()
    }


def _peripheral_readings(
    host: Any,
) -> dict[tuple[str, int], dict[str, object]] | None:
    """Extract valid entity-used peripheral readings from a nonempty host section."""
    alarm = _alarm_host_status(host)
    if alarm is None:
        return None
    ex_dev = alarm.get("ExDevStatus")
    if not isinstance(ex_dev, dict):
        return None
    keys = _PERIPHERAL_LISTS.keys() & ex_dev.keys()
    if not keys:
        return None
    readings: dict[tuple[str, int], dict[str, object]] = {}
    has_any = False
    for list_key in keys:
        kind = _PERIPHERAL_LISTS[list_key]
        indexed = _index_wrapped_rows(ex_dev.get(list_key), kind)
        if indexed is None:
            return None
        if indexed:
            has_any = True
        specs = _PERIPHERAL_FIELDS.get(kind)
        if specs is None:
            continue
        for device_id, node in indexed.items():
            readings[(kind, device_id)] = _extract_readings(node, specs)
    return readings if has_any else None


def _changed_fields(
    previous: Mapping[Any, Mapping[str, object]] | None,
    current: Mapping[Any, Mapping[str, object]] | None,
) -> set[str]:
    """Collect fixed field names once per family, without IDs or readings."""
    changed = set()
    if not previous or not current:
        return changed
    for key in previous.keys() & current.keys():
        prev_fields = previous[key]
        curr_fields = current[key]
        for field in prev_fields.keys() & curr_fields.keys():
            if _value_changed(prev_fields[field], curr_fields[field]):
                changed.add(f"{key[0]}.{field}" if isinstance(key, tuple) else field)
    return changed


def _both_matched(
    section: str,
    previous_comparison: Mapping[str, str] | None,
    current_comparison: Mapping[str, str] | None,
) -> bool:
    """Require consecutive ``match`` comparison labels for one section."""
    if not isinstance(previous_comparison, Mapping) or not isinstance(
        current_comparison, Mapping
    ):
        return False
    return (
        previous_comparison.get(section) == COMPARISON_MATCH
        and current_comparison.get(section) == COMPARISON_MATCH
    )


def matched_changes(
    previous_host: Any,
    previous_comparison: Mapping[str, str] | None,
    current_host: Any,
    current_comparison: Mapping[str, str] | None,
) -> set[str]:
    """Return the sections where both sources confirmed a reading change."""
    return set(matched_change_fields(
        previous_host, previous_comparison, current_host, current_comparison
    ))


def matched_change_fields(
    previous_host: Any,
    previous_comparison: Mapping[str, str] | None,
    current_host: Any,
    current_comparison: Mapping[str, str] | None,
) -> dict[str, set[str]]:
    """Return sections with a confirmed meaningful change across two matched polls.

    Each section (``peripherals``, ``hub_batteries``) is evaluated independently.
    Both comparison dictionaries must carry ``"match"`` for that section, and
    both raw host dictionaries must contain well-formed, nonempty data for that
    section with at least one valid entity-used reading changing on the same
    device identity (same battery ID or same peripheral kind and ID).
    """
    changed: dict[str, set[str]] = {}
    for section, readings in (
        ("hub_batteries", _battery_readings), ("peripherals", _peripheral_readings),
    ):
        if _both_matched(section, previous_comparison, current_comparison):
            fields = _changed_fields(readings(previous_host), readings(current_host))
            if fields:
                changed[section] = fields
    return changed


def _parse_host_batteries_for_reuse(
    host: Any,
) -> dict[int, dict[str, object]] | None:
    """Validate host BatteryList strictly for conservative offline reuse checks."""
    alarm = _alarm_host_status(host)
    if alarm is None:
        return None
    indexed = _index_wrapped_rows(alarm.get("BatteryList"), "Battery")
    if not indexed:
        return None
    validated: dict[int, dict[str, object]] = {}
    for battery_id, node in indexed.items():
        readings = _validate_node_readings(node, _BATTERY_FIELDS)
        if readings is None:
            return None
        validated[battery_id] = readings
    return validated


def _parse_host_peripherals_for_reuse(
    host: Any,
) -> tuple[frozenset[str], dict[str, set[int]], dict[tuple[str, int], dict[str, object]]] | None:
    """Validate host ExDevStatus strictly for conservative offline reuse checks."""
    alarm = _alarm_host_status(host)
    if alarm is None:
        return None
    ex_dev = alarm.get("ExDevStatus")
    if not isinstance(ex_dev, dict):
        return None
    # Validate metadata with the actual wire model too. The live parser
    # skips malformed remotes and logs a warning, so validate those rows
    # separately here and reject any that would be dropped.
    try:
        section = ex_dev.copy()
        remotes = section.pop("RemoteList", [])
        if not isinstance(remotes, list):
            return None
        for row in remotes:
            RemoteList.from_dict(row)
        ExDevStatus.from_dict(section)
    except (AssertionError, KeyError, TypeError, ValueError):
        return None
    list_keys = frozenset(_PERIPHERAL_LISTS.keys() & ex_dev.keys())
    if not list_keys:
        return None
    ids_by_kind: dict[str, set[int]] = {}
    readings: dict[tuple[str, int], dict[str, object]] = {}
    for list_key in list_keys:
        kind = _PERIPHERAL_LISTS[list_key]
        indexed = _index_wrapped_rows(ex_dev.get(list_key), kind)
        if indexed is None:
            return None
        ids_by_kind[kind] = set(indexed)
        specs = _PERIPHERAL_FIELDS.get(kind)
        if specs is None:
            continue
        for device_id, node in indexed.items():
            parsed = _validate_node_readings(
                node, specs, int_fields=_PERIPHERAL_INT_FIELDS
            )
            if parsed is None:
                return None
            readings[(kind, device_id)] = parsed
    if not readings:
        return None
    return list_keys, ids_by_kind, readings


def can_reuse_host_hub_batteries(
    host: Any,
    *,
    previous_host: Any = None,
    prior_ids: Collection[int] | None = None,
) -> bool:
    """Conservatively check whether host hub batteries could avoid a direct read.

    Offline evaluation helper only; never substitutes live coordinator data.
    """
    current = _parse_host_batteries_for_reuse(host)
    if current is None:
        return False
    if prior_ids is not None:
        if isinstance(prior_ids, (str, bytes)) or not isinstance(
            prior_ids, Collection
        ):
            return False
        for battery_id in prior_ids:
            if not _is_valid_id(battery_id) or battery_id not in current:
                return False
    if previous_host is not None:
        previous = _parse_host_batteries_for_reuse(previous_host)
        if previous is None:
            return False
        for battery_id, fields in previous.items():
            if battery_id not in current or not fields.keys() <= current[battery_id].keys():
                return False
    return True


def can_reuse_host_peripherals(
    host: Any,
    *,
    previous_host: Any = None,
    expected_lists: Collection[str] | None = None,
    prior_devices: Mapping[str, Collection[int]] | None = None,
) -> bool:
    """Conservatively check whether host peripherals could avoid a direct read.

    Offline evaluation helper only; never substitutes live coordinator data.
    """
    parsed = _parse_host_peripherals_for_reuse(host)
    if parsed is None:
        return False
    list_keys, ids_by_kind, readings = parsed

    if expected_lists is not None:
        if isinstance(expected_lists, (str, bytes)) or not isinstance(
            expected_lists, Collection
        ):
            return False
        for list_key in expected_lists:
            if not isinstance(list_key, str) or list_key not in list_keys:
                return False

    if prior_devices is not None:
        if not isinstance(prior_devices, Mapping):
            return False
        for kind, ids in prior_devices.items():
            if kind not in _PERIPHERAL_KINDS:
                return False
            if isinstance(ids, (str, bytes)) or not isinstance(ids, Collection):
                return False
            current_ids = ids_by_kind.get(kind, set())
            for device_id in ids:
                if not _is_valid_id(device_id) or device_id not in current_ids:
                    return False

    if previous_host is not None:
        previous = _parse_host_peripherals_for_reuse(previous_host)
        if previous is None:
            return False
        prev_lists, prev_ids, prev_readings = previous
        if not prev_lists <= list_keys:
            return False
        if any(not ids <= ids_by_kind[kind] for kind, ids in prev_ids.items()):
            return False
        if any(not fields.keys() <= readings[key].keys() for key, fields in prev_readings.items()):
            return False
    return True


def evaluate_host_reuse(
    host: Any,
    *,
    previous_host: Any = None,
    expected_peripheral_lists: Collection[str] | None = None,
    prior_peripherals: Mapping[str, Collection[int]] | None = None,
    prior_batteries: Collection[int] | None = None,
) -> dict[str, str]:
    """Evaluate per-section host reuse vs direct fallback without substituting data.

    Returns fixed anonymous labels (``"host"`` or ``"direct"``) independently for
    ``peripherals`` and ``hub_batteries``.
    """
    return {
        "peripherals": (
            SOURCE_HOST
            if can_reuse_host_peripherals(
                host,
                previous_host=previous_host,
                expected_lists=expected_peripheral_lists,
                prior_devices=prior_peripherals,
            )
            else SOURCE_DIRECT
        ),
        "hub_batteries": (
            SOURCE_HOST
            if can_reuse_host_hub_batteries(
                host,
                previous_host=previous_host,
                prior_ids=prior_batteries,
            )
            else SOURCE_DIRECT
        ),
    }
