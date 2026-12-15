"""Validate diagnostic readings already stored on the coordinator.

These helpers do not fetch from the panel. ``False`` and ``0`` are real
readings. Unknown binary tokens and non-finite measurements stay unavailable.
"""

from __future__ import annotations

from math import isfinite

# Remote low-battery vocabulary. Matching is exact, including case.
_CHARGE_LOW = {"normal": False, "lowPower": True}
# Connectivity and siren output. Tokens are compared case-insensitively.
_ONLINE = {"online": True, "offline": False}
_SOUNDING = {"on": True, "off": False}


def finite_number(value: object) -> int | float | None:
    """Return a finite int or float, including 0. Reject bools, NaN, and Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not isfinite(value):
        return None
    return value


def nonempty_text(value: object) -> str | None:
    """Return a string that contains something other than whitespace."""
    if isinstance(value, str) and value.strip():
        return value
    return None


def strict_bool(value: object) -> bool | None:
    """Return a real boolean. ``False`` is valid; other types are unknown."""
    if isinstance(value, bool):
        return value
    return None


def known_flag(
    value: object, mapping: dict[str, bool], *, casefold: bool = False
) -> bool | None:
    """Map a known token to a boolean. Unknown or non-string values stay unknown."""
    if not isinstance(value, str) or not value:
        return None
    token = value.casefold() if casefold else value
    return mapping.get(token)


def binary_reading(key: str, raw: object) -> bool | None:
    """Interpret one peripheral or siren binary field without inventing a state."""
    if key == "online":
        return known_flag(raw, _ONLINE, casefold=True)
    if key == "battery-low":
        return known_flag(raw, _CHARGE_LOW)
    if key == "sounding":
        return known_flag(raw, _SOUNDING, casefold=True)
    return strict_bool(raw)


def percentage(value: object) -> int | float | None:
    """Only finite values in the inclusive range 0–100 are percentages."""
    number = finite_number(value)
    return number if number is not None and 0 <= number <= 100 else None


def battery_index(rows: object) -> dict[int, dict]:
    """Exclude ambiguous IDs independent of record order, retaining other batteries."""
    if not isinstance(rows, (list, tuple)):
        return {}
    result = {}
    seen = set()
    for row in rows:
        number = row.get("id") if isinstance(row, dict) else None
        if type(number) is not int or number < 0:
            continue
        if number in seen:
            result.pop(number, None)
            continue
        seen.add(number)
        result[number] = row
    return result
