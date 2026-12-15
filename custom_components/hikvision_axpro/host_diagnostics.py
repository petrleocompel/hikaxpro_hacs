"""Read host and AC fields from payloads the coordinator already fetched.

The stored host response stays intact, including sibling ``BatteryList`` and
``CommuniStatus``. Callers use :func:`extract_host_status` for the nested
``AlarmHostStatus.HostStatus`` object, the legacy top-level ``HostStatus``
object, or a flat status dict.
"""

from __future__ import annotations

from typing import Any

_HOST_FIELD_KEYS = frozenset(
    {
        "status",
        "hostStatus",
        "workStatus",
        "state",
        "faultNum",
        "tamperEvident",
        "ACConnect",
        "charge",
        "battery",
        "AC",
        "ac",
    }
)
_EXPLICIT_STATUS_KEYS = ("status", "hostStatus", "workStatus", "state")
_HEALTHY_SUMMARIES = frozenset({"ok", "normal", "online", "ready", "healthy"})
_AC_ON = frozenset({"normal", "on", "ok", "true", "present"})
_AC_OFF = frozenset({"break", "off", "false"})
_MISSING = object()

AC_SOURCE_VALID = "valid"
AC_SOURCE_MISSING = "missing"
AC_SOURCE_INVALID = "invalid"
AC_SOURCE_REQUEST_FAILED = "request_failed"
AC_SOURCE_SKIPPED = "skipped"
AC_SOURCE_STATUSES = (
    AC_SOURCE_VALID,
    AC_SOURCE_MISSING,
    AC_SOURCE_INVALID,
    AC_SOURCE_REQUEST_FAILED,
    AC_SOURCE_SKIPPED,
)


def store_host_status(payload: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Keep a dict payload and its extracted host object.

    Non-dict payloads are dropped so later reads do not call mapping methods
    on unexpected types. Sibling lists on a dict payload are not removed.
    """
    if not isinstance(payload, dict):
        return None, None
    return payload, extract_host_status(payload)


def extract_host_status(payload: Any) -> dict[str, Any] | None:
    """Return the host object, leaving the original payload unchanged."""
    if not isinstance(payload, dict):
        return None

    if "AlarmHostStatus" in payload:
        alarm = payload.get("AlarmHostStatus")
        if not isinstance(alarm, dict):
            return None
        nested = alarm.get("HostStatus")
        if isinstance(nested, dict):
            return nested
        return None

    if "HostStatus" in payload:
        legacy = payload.get("HostStatus")
        if isinstance(legacy, dict):
            return legacy
        return None

    if _HOST_FIELD_KEYS.intersection(payload):
        return payload
    return None


def host_fault_count(host: Any) -> int | None:
    """Return ``faultNum`` when it is a non-negative number.

    ``0`` is a real count. Missing, boolean, and unrecognized values are
    unknown (``None``), not zero.
    """
    if not isinstance(host, dict) or "faultNum" not in host:
        return None
    return _parse_count(host.get("faultNum"))


def host_tamper_evident(host: Any) -> bool | None:
    """Return ``tamperEvident`` only when it is a boolean.

    ``False`` is a real value. Missing and unrecognized values are unknown.
    """
    if not isinstance(host, dict) or "tamperEvident" not in host:
        return None
    value = host.get("tamperEvident")
    if isinstance(value, bool):
        return value
    return None


def host_health_summary(host: Any) -> str | None:
    """Summarize host health without inventing a healthy state.

    A conflicting status, a positive fault count or active tamper takes
    precedence over an explicit healthy status.
    ``ok`` is also reported when both ``faultNum`` is ``0`` and ``tamperEvident``
    is ``False``. Any thinner evidence stays unavailable.
    """
    if not isinstance(host, dict):
        return None

    fault = host_fault_count(host)
    tamper = host_tamper_evident(host)
    explicit = _explicit_status(host)
    problem = _problem_summary(fault, tamper)

    if explicit is not None:
        if problem is not None and explicit.strip().lower() in _HEALTHY_SUMMARIES:
            return problem
        return explicit
    if problem is not None:
        return problem
    if fault == 0 and tamper is False:
        return "ok"
    return None


def ac_power_is_on(standalone: Any, host: Any) -> bool | None:
    """Return whether mains power is present.

    Documented ``ACPowerStatus.connect`` (``normal`` / ``break``) and the
    legacy ``AcPowerStatus.status`` or flat ``status`` shapes win. A missing
    standalone value falls back to boolean ``ACConnect`` on the host object.
    Unrecognized standalone values stay unknown and do not use the fallback.
    """
    parsed = _standalone_ac(standalone)
    if parsed is not _MISSING:
        return parsed
    if isinstance(host, dict) and "ACConnect" in host:
        value = host.get("ACConnect")
        if isinstance(value, bool):
            return value
    return None


def classify_direct_ac(
    standalone: Any, *, request_failed: bool = False, skipped: bool = False
) -> str:
    """Classify the direct AC payload with a fixed label and no power state."""
    if skipped:
        return AC_SOURCE_SKIPPED
    if request_failed:
        return AC_SOURCE_REQUEST_FAILED
    return _classify_ac_value(_standalone_ac(standalone))


def classify_host_ac(payload: Any, *, request_failed: bool = False) -> str:
    """Classify the host AC field independently with a fixed label."""
    if request_failed:
        return AC_SOURCE_REQUEST_FAILED
    return _classify_ac_value(_host_ac(payload))


def classify_ac_sources(
    standalone: Any,
    host: Any,
    *,
    direct_failed: bool = False,
    direct_skipped: bool = False,
    host_failed: bool = False,
) -> dict[str, str]:
    """Classify both AC sources independently without leaking power state."""
    return {
        "direct": classify_direct_ac(
            standalone, request_failed=direct_failed, skipped=direct_skipped
        ),
        "host": classify_host_ac(host, request_failed=host_failed),
    }


def _problem_summary(fault: int | None, tamper: bool | None) -> str | None:
    if fault is not None and fault > 0:
        return "fault"
    if tamper is True:
        return "tamper"
    return None


def _explicit_status(host: dict[str, Any]) -> str | None:
    """Prefer a reported problem when the panel supplies multiple status keys."""
    healthy = None
    for key in _EXPLICIT_STATUS_KEYS:
        value = host.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        if value.strip().lower() not in _HEALTHY_SUMMARIES:
            return value
        if healthy is None:
            healthy = value
    return healthy


def _parse_count(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer() and value >= 0:
        return int(value)
    return None


def _standalone_ac(data: Any) -> bool | None | object:
    if data is None:
        return _MISSING
    if not isinstance(data, dict):
        return None

    for key in ("ACPowerStatus", "AcPowerStatus"):
        if key not in data:
            continue
        node = data[key]
        if not isinstance(node, dict):
            return None
        if "connect" in node:
            return _interpret_ac(node.get("connect"))
        if "status" in node:
            return _interpret_ac(node.get("status"))
        return _MISSING

    if "connect" in data:
        return _interpret_ac(data.get("connect"))
    if "status" in data:
        return _interpret_ac(data.get("status"))
    return _MISSING


def _interpret_ac(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _AC_ON:
            return True
        if token in _AC_OFF:
            return False
    return None


def _classify_ac_value(parsed: bool | None | object) -> str:
    if parsed is _MISSING:
        return AC_SOURCE_MISSING
    if isinstance(parsed, bool):
        return AC_SOURCE_VALID
    return AC_SOURCE_INVALID


def _host_ac(payload: Any) -> bool | None | object:
    if payload is None:
        return _MISSING
    if not isinstance(payload, dict):
        return None

    if "AlarmHostStatus" in payload:
        alarm = payload.get("AlarmHostStatus")
        if not isinstance(alarm, dict):
            return None
        if "HostStatus" not in alarm:
            return _MISSING
        node = alarm.get("HostStatus")
        if not isinstance(node, dict):
            return None
    elif "HostStatus" in payload:
        node = payload.get("HostStatus")
        if not isinstance(node, dict):
            return None
    else:
        node = payload

    if "ACConnect" not in node:
        return _MISSING
    value = node.get("ACConnect")
    if isinstance(value, bool):
        return value
    return None


def communication_values(payload: Any) -> dict[str, bool | int]:
    """Project documented CommuniStatus fields onto fixed diagnostic keys."""
    if not isinstance(payload, dict):
        return {}
    host = payload.get("AlarmHostStatus", payload)
    node = host.get("CommuniStatus") if isinstance(host, dict) else None
    if not isinstance(node, dict):
        return {}

    values: dict[str, bool | int] = {}
    for key in ("wired", "wifi", "mobile", "cloud"):
        status = node.get(key)
        if status in ("normal", "break"):
            values[key] = status == "normal"
    wired = node.get("wired")
    if wired in ("normal", "break", "ipConflict"):
        values["ip-conflict"] = wired == "ipConflict"

    for key in ("wifi", "mobile"):
        level = node.get(f"{key}Signal")
        # The guide allows a string for mobileSignal. Both sample panels use numbers.
        if key == "mobile" and level in ("0", "1", "2", "3", "4"):
            level = int(level)
        if type(level) is int and 0 <= level <= 4:
            values[f"{key}-signal"] = level
    return values
