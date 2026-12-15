"""Compare paired reads without substituting values or retaining extra payloads."""

from __future__ import annotations

from .host_diagnostics import ac_power_is_on, extract_host_status

COMPARISON_MATCH = "match"
COMPARISON_DIFFERENT = "different"
COMPARISON_BOTH_EMPTY = "both_empty"
COMPARISON_UNAVAILABLE = "unavailable"
COMPARISON_SKIPPED = "skipped"

COMPARISON_LABELS: dict[str, tuple[str, ...]] = {
    "ac_power": (
        COMPARISON_MATCH,
        COMPARISON_DIFFERENT,
        COMPARISON_UNAVAILABLE,
        COMPARISON_SKIPPED,
    ),
    "hub_batteries": (
        COMPARISON_MATCH,
        COMPARISON_DIFFERENT,
        COMPARISON_BOTH_EMPTY,
        COMPARISON_UNAVAILABLE,
    ),
    "peripherals": (
        COMPARISON_MATCH,
        COMPARISON_DIFFERENT,
        COMPARISON_BOTH_EMPTY,
        COMPARISON_UNAVAILABLE,
    ),
}

_PERIPHERAL_LISTS = {
    "OutputList": "Output", "OutputModList": "OutputMod",
    "SirenList": "Siren", "RepeaterList": "Repeater",
    "KeypadList": "Keypad", "RemoteList": "Remote",
    "ExtensionList": "ExtensionModule", "CardReaderList": "CardReader",
    "TransmitterList": "Transmitter",
}


def _same(left, right) -> bool:
    """JSON equality with strict scalar types and list ordering."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same(v, right[k]) for k, v in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


def _compare_lists(host, direct, fields: dict[str, str]) -> str:
    """Require identified rows and distinguish absent lists from empty ones."""
    if not isinstance(host, dict) or not isinstance(direct, dict):
        return COMPARISON_UNAVAILABLE
    keys = fields.keys() & (host.keys() | direct.keys())
    if not keys:
        return COMPARISON_UNAVAILABLE
    empty = True
    for key in keys:
        for source in (host, direct):
            rows = source.get(key)
            if not isinstance(rows, list):
                return COMPARISON_UNAVAILABLE
            seen = set()
            for row in rows:
                node = row.get(fields[key]) if isinstance(row, dict) else None
                number = node.get("id") if isinstance(node, dict) else None
                if type(number) is not int or number < 0 or number in seen:
                    return COMPARISON_UNAVAILABLE
                seen.add(number)
                empty = False
    try:
        if not _same(host, direct):
            return COMPARISON_DIFFERENT
    except RecursionError:
        # Comparison must never invalidate an otherwise usable refresh.
        return COMPARISON_UNAVAILABLE
    return COMPARISON_BOTH_EMPTY if empty else COMPARISON_MATCH


BATTERY_FIELDS = ("percent", "voltage", "status")
BATTERY_DIFFERENCES = (*BATTERY_FIELDS, "inventory", "order", "other")


def battery_differences(host: dict, direct: dict) -> frozenset[str]:
    """Explain a validated 'different' pair once per category, matching rows by ID."""
    left = {row["Battery"]["id"]: row for row in host["AlarmHostStatus"]["BatteryList"]}
    right = {row["Battery"]["id"]: row for row in direct["BatteryList"]}
    differences = set()
    if left.keys() != right.keys():
        differences.add("inventory")
    elif list(left) != list(right):
        differences.add("order")
    for number in left.keys() & right.keys():
        a, b = left[number], right[number]
        for field in BATTERY_FIELDS:
            if (field in a["Battery"]) != (field in b["Battery"]) or not _same(
                a["Battery"].get(field), b["Battery"].get(field)
            ):
                differences.add(field)
        for first, second, excluded in (
            (a, b, ("Battery",)), (a["Battery"], b["Battery"], BATTERY_FIELDS)
        ):
            if any(
                key not in first or key not in second or not _same(first[key], second[key])
                for key in (first.keys() | second.keys()).difference(excluded)
            ):
                differences.add("other")
    return frozenset(differences)


def compare_poll_sources(
    host, peripherals, batteries, ac, *, ac_skipped: bool = False
) -> dict[str, str]:
    """Return fixed labels only. This is snapshot equality, not a freshness test."""
    nested = host.get("AlarmHostStatus") if isinstance(host, dict) else None
    if not isinstance(nested, dict):
        nested = {}
    if ac_skipped:
        ac_result = COMPARISON_SKIPPED
    else:
        power = ac_power_is_on(ac, None)  # Do not let the usual host fallback compare to itself.
        host_power = ac_power_is_on(None, extract_host_status(host))
        ac_result = COMPARISON_UNAVAILABLE
        if power is not None and host_power is not None:
            ac_result = COMPARISON_MATCH if power == host_power else COMPARISON_DIFFERENT
    return {
        "ac_power": ac_result,
        "hub_batteries": _compare_lists(
            {"BatteryList": nested.get("BatteryList")},
            {"BatteryList": batteries.get("BatteryList") if isinstance(batteries, dict) else None},
            {"BatteryList": "Battery"},
        ),
        "peripherals": _compare_lists(
            nested.get("ExDevStatus"),
            peripherals.get("ExDevStatus") if isinstance(peripherals, dict) else None,
            _PERIPHERAL_LISTS,
        ),
    }
