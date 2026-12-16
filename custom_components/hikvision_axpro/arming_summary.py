"""Bounded per-burst aggregation of live AX Pro arm/disarm reports.

Pure standard-library helpers. No logging, no disk writes, no network access,
and no retention of raw payload strings, area names, or unknown values.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from time import monotonic
from typing import Final, Protocol

from .cid_details import CID_ARMING_MODES, CID_DIRECTIONS, MAX_CID_NUMERIC_ID

__all__ = (
    "ArmingSummary",
    "ArmingSummaryAggregator",
    "MAX_BURST_AREAS",
    "MAX_BURST_SECONDS",
    "SILENCE_FLUSH_SECONDS",
)

SILENCE_FLUSH_SECONDS: Final[float] = 1.5
MAX_BURST_SECONDS: Final[float] = 10.0
MAX_BURST_AREAS: Final[int] = 256


class _TimerHandle(Protocol):
    """Minimal cancellable handle returned by an event loop timer."""

    def cancel(self) -> None: ...


class _LoopLike(Protocol):
    """Minimal monotonic-clock and single-timer interface (asyncio loop compatible)."""

    def time(self) -> float: ...

    def call_at(self, when: float, callback: Callable[[], None]) -> _TimerHandle: ...


@dataclass(frozen=True, slots=True)
class ArmingSummary:
    """Validated, bounded summary for one burst of arm/disarm area reports."""

    direction: str
    area_ids: tuple[int, ...]
    arming_mode: str | None = None

    @property
    def area_count(self) -> int:
        """Return the number of distinct areas in this summary."""
        return len(self.area_ids)

    def to_attributes(self, sequence: int) -> dict[str, int | str | list[int]]:
        """Return fresh Home Assistant event attributes without stale optional keys."""
        attributes: dict[str, int | str | list[int]] = {
            "sequence": sequence,
            "area_ids": list(self.area_ids),
            "area_count": len(self.area_ids),
        }
        if self.arming_mode is not None:
            attributes["arming_mode"] = self.arming_mode
        return attributes


def _parse_arming_report(
    details: Mapping[str, object] | None,
) -> tuple[int, str, str | None] | None:
    """Return validated (area_id, direction, arming_mode) or None when invalid."""
    if not isinstance(details, Mapping):
        return None
    area_id = details.get("area_id")
    if type(area_id) is not int or not (0 <= area_id <= MAX_CID_NUMERIC_ID):
        return None
    direction = details.get("direction")
    if type(direction) is not str or direction not in CID_DIRECTIONS:
        return None
    if "arming_mode" not in details:
        return area_id, direction, None
    arming_mode = details["arming_mode"]
    if type(arming_mode) is str and arming_mode in CID_ARMING_MODES:
        return area_id, direction, arming_mode
    return None


class ArmingSummaryAggregator:
    """Group distinct-area arm/disarm bursts with monotonic loop-time deadlines."""

    __slots__ = (
        "_areas",
        "_arming_mode",
        "_closed",
        "_deadline",
        "_direction",
        "_first_at",
        "_get_loop",
        "_max_areas",
        "_max_burst_seconds",
        "_on_summary",
        "_silence_seconds",
        "_timer",
        "_timer_token",
    )

    def __init__(
        self,
        on_summary: Callable[[ArmingSummary], None],
        get_loop: Callable[[], _LoopLike | None],
        *,
        silence_seconds: float = SILENCE_FLUSH_SECONDS,
        max_burst_seconds: float = MAX_BURST_SECONDS,
        max_areas: int = MAX_BURST_AREAS,
    ) -> None:
        self._on_summary = on_summary
        self._get_loop = get_loop
        self._silence_seconds = silence_seconds
        self._max_burst_seconds = max_burst_seconds
        self._max_areas = max_areas
        self._direction: str | None = None
        self._arming_mode: str | None = None
        self._areas: set[int] = set()
        self._first_at: float = 0.0
        self._deadline: float = 0.0
        self._timer: _TimerHandle | None = None
        self._timer_token: int = 0
        self._closed: bool = False

    @property
    def closed(self) -> bool:
        """Return True after permanent cleanup."""
        return self._closed

    @property
    def has_pending(self) -> bool:
        """Return True when an unflushed burst is buffered."""
        return self._direction is not None

    def _loop_and_now(self) -> tuple[_LoopLike | None, float]:
        loop = self._get_loop()
        if loop is not None:
            return loop, loop.time()
        return None, monotonic()

    def _cancel_timer(self) -> None:
        self._timer_token += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _reset_pending(self) -> None:
        self._cancel_timer()
        self._direction = None
        self._arming_mode = None
        self._areas.clear()
        self._first_at = 0.0
        self._deadline = 0.0

    def _schedule(self, loop: _LoopLike | None, deadline: float) -> None:
        if self._timer is not None and deadline == self._deadline:
            return
        self._cancel_timer()
        self._deadline = deadline
        if loop is None:
            return
        token = self._timer_token
        self._timer = loop.call_at(deadline, lambda: self._on_timer(token))

    def _on_timer(self, token: int) -> None:
        if self._closed or token != self._timer_token:
            return
        self._timer = None
        self.flush()

    def handle_report(self, details: Mapping[str, object] | None) -> None:
        """Ingest one post-dedup arm_and_disarm report."""
        if self._closed:
            return
        loop, now = self._loop_and_now()
        if self._direction is not None and now >= self._deadline:
            self.flush()
            if self._closed:
                return

        parsed = _parse_arming_report(details)
        if parsed is None:
            self.flush()
            return

        area_id, direction, arming_mode = parsed
        if self._direction is not None and (
            direction != self._direction
            or arming_mode != self._arming_mode
            or area_id in self._areas
        ):
            self.flush()
            if self._closed:
                return

        if self._direction is None:
            self._direction = direction
            self._arming_mode = arming_mode
            self._areas = {area_id}
            self._first_at = now
        else:
            self._areas.add(area_id)

        if len(self._areas) >= self._max_areas:
            self.flush()
            return

        deadline = min(
            now + self._silence_seconds,
            self._first_at + self._max_burst_seconds,
        )
        self._schedule(loop, deadline)

    def flush(self) -> None:
        """Publish any buffered burst immediately and clear pending state."""
        if self._closed or self._direction is None:
            return
        summary = ArmingSummary(
            direction=self._direction,
            area_ids=tuple(sorted(self._areas)),
            arming_mode=self._arming_mode,
        )
        self._reset_pending()
        self._on_summary(summary)

    def cancel(self) -> None:
        """Cancel any pending timer and drop buffered reports without publishing."""
        self._reset_pending()

    def close(self) -> None:
        """Permanently stop aggregating, cancel timer, and drop buffered reports."""
        self._closed = True
        self._reset_pending()
