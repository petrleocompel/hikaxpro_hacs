"""Fixed-size anonymous evidence for one manual HTTP observation."""

from __future__ import annotations

from dataclasses import dataclass

from .model import Status
from .stream_parser import CID_SHAPE_FLAGS, COUNT_KEYS

_ACTIVE = ("cid_zone_alarm_tamper", "cid_arm_and_disarm", "cid_active_other")


@dataclass(slots=True)
class _Timing:
    """Elapsed milliseconds from the manual start. Never store panel times."""

    count: int = 0
    first: int | None = None
    last: int | None = None
    minimum: int | None = None
    maximum: int | None = None

    def record(self, elapsed: int) -> None:
        if self.last is None:
            self.first = elapsed
        else:
            gap = elapsed - self.last
            self.minimum = gap if self.minimum is None else min(self.minimum, gap)
            self.maximum = gap if self.maximum is None else max(self.maximum, gap)
        self.last = elapsed
        self.count += 1

    def snapshot(self) -> dict:
        result = {"count": self.count, "first_ms": self.first, "last_ms": self.last}
        if self.count > 1:
            result.update(
                min_gap_ms=self.minimum,
                max_gap_ms=self.maximum,
                mean_gap_ms=round((self.last - self.first) / (self.count - 1), 1),
            )
        return result


class StreamSummary:
    """Aggregate only allowlisted categories, keeping no per-message history."""

    def __init__(self) -> None:
        self._timings: dict[str, _Timing] = {}
        self._shapes: dict[str, dict[str, int]] = {"active": {}, "inactive": {}}
        self._examples: dict[str, _Timing] = {}
        self._pir = _Timing()
        self._polls = 0
        self._failures = 0
        self._poll_signals: dict[str, _Timing] = {}

    def record_message(self, key: str, flags: frozenset[str], elapsed: int) -> bool:
        """Return whether a new category was seen for the first time."""
        if key not in COUNT_KEYS:
            return False
        timing = self._timings.setdefault(key, _Timing())
        timing.record(elapsed)
        if key == "other_messages" and "pir" in flags:
            self._pir.record(elapsed)
        if key in _ACTIVE or key == "cid_inactive":
            state = "inactive" if key == "cid_inactive" else "active"
            shape = self._shapes[state]
            # Require all fields on one envelope before counting the #143 shape.
            if {"container", "zone_alarm_tamper", "code_1103", "zone", "system"} <= flags:
                self._examples.setdefault(state, _Timing()).record(elapsed)
            for flag in CID_SHAPE_FLAGS:
                if flag in flags:
                    shape[flag] = shape.get(flag, 0) + 1
            if "container" not in flags and "ambiguous" not in flags:
                shape["no_container"] = shape.get("no_container", 0) + 1
            if "container" in flags and "type" not in flags:
                shape["no_type"] = shape.get("no_type", 0) + 1
        return timing.count == 1

    def record_poll(self, coordinator, elapsed: int) -> None:
        """Count samples with a signal, never interpret them as distinct events."""
        if not coordinator.last_update_success:
            self._failures += 1
            return
        self._polls += 1
        zones = (coordinator.zones or {}).values()
        areas = coordinator.sub_systems.values()
        signals = {
            "zone_trigger": any(zone.status is Status.TRIGGER for zone in zones),
            "zone_alarm": any(zone.alarm is True for zone in zones),
            "area_alarm": any(area.alarm is True for area in areas),
        }
        for key, present in signals.items():
            if present:
                self._poll_signals.setdefault(key, _Timing()).record(elapsed)

    def snapshot(self) -> dict:
        return {
            "cid_fields": {state: dict(fields) for state, fields in self._shapes.items()},
            "sample_1103": {key: value.snapshot() for key, value in self._examples.items()},
            "pir_messages": self._pir.snapshot() if self._pir.count else {},
            "message_timing": {key: value.snapshot() for key, value in self._timings.items()},
            "poll_samples": {
                "successes": self._polls,
                "failures": self._failures,
                "signals": {key: value.snapshot() for key, value in self._poll_signals.items()},
            },
        }
