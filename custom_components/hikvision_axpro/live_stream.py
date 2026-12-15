"""Continuous read-only AX Pro alertStream event loop.

Runs one isolated alertStream connection at a time using observe_stream().
No logging, no disk writes, no client mutations or calls, no raw payload
retention, and no digest persistence or exposure to Home Assistant.
"""

from __future__ import annotations

import asyncio
from asyncio import sleep
from collections.abc import Callable
from time import monotonic
from typing import Any, Final

from .stream_probe import COUNT_KEYS, OUTCOMES, observe_stream

__all__ = (
    "BACKOFF_SECONDS",
    "COORDINATOR_PAUSE_SECONDS",
    "DEDUP_WINDOW_SECONDS",
    "EVENT_ARM_AND_DISARM",
    "EVENT_TYPES",
    "EVENT_ZONE_ALARM_TAMPER",
    "HEALTHY_MIN_SECONDS",
    "HEALTHY_RECONNECT_SECONDS",
    "LiveStream",
    "MAX_DEDUP_ENTRIES",
    "STATUSES",
    "STATUS_AUTH_REQUIRED",
    "STATUS_CONNECTING",
    "STATUS_LISTENING",
    "STATUS_RETRYING",
    "STATUS_STOPPED",
    "STATUS_UNSUPPORTED",
)

STATUS_CONNECTING: Final[str] = "connecting"
STATUS_LISTENING: Final[str] = "listening"
STATUS_RETRYING: Final[str] = "retrying"
STATUS_AUTH_REQUIRED: Final[str] = "auth_required"
STATUS_UNSUPPORTED: Final[str] = "unsupported"
STATUS_STOPPED: Final[str] = "stopped"

STATUSES: Final[tuple[str, ...]] = (
    STATUS_CONNECTING,
    STATUS_LISTENING,
    STATUS_RETRYING,
    STATUS_AUTH_REQUIRED,
    STATUS_UNSUPPORTED,
    STATUS_STOPPED,
)

EVENT_ZONE_ALARM_TAMPER: Final[str] = "zone_alarm_tamper"
EVENT_ARM_AND_DISARM: Final[str] = "arm_and_disarm"
EVENT_TYPES: Final[tuple[str, ...]] = (
    EVENT_ZONE_ALARM_TAMPER,
    EVENT_ARM_AND_DISARM,
)

_LIVE_EVENT_MAP: Final[dict[str, str]] = {
    "cid_zone_alarm_tamper": EVENT_ZONE_ALARM_TAMPER,
    "cid_arm_and_disarm": EVENT_ARM_AND_DISARM,
}

_HEALTHY_OUTCOMES: Final[frozenset[str]] = frozenset(
    {"complete", "time_limit", "part_limit"}
)
_UNSUPPORTED_OUTCOMES: Final[frozenset[str]] = frozenset(
    {"unsupported", "invalid"}
)
_TERMINAL_STATUSES: Final[frozenset[str]] = frozenset(
    {STATUS_AUTH_REQUIRED, STATUS_UNSUPPORTED}
)
_DIGEST_LEN: Final[int] = 16

HEALTHY_MIN_SECONDS: Final[int] = 60
HEALTHY_RECONNECT_SECONDS: Final[int] = 2
BACKOFF_SECONDS: Final[tuple[int, ...]] = (15, 30, 60, 120, 240, 300)
COORDINATOR_PAUSE_SECONDS: Final[int] = 30
DEDUP_WINDOW_SECONDS: Final[float] = 0.25
MAX_DEDUP_ENTRIES: Final[int] = 128


def _has_useful_traffic(counts: dict[str, int], saw_live: bool) -> bool:
    """Return whether at least one recognized stream message was parsed."""
    if saw_live:
        return True
    return any(
        type(value := counts.get(key)) is int and value > 0
        for key in COUNT_KEYS
    )


class LiveStream:
    """Manage one continuous read-only alertStream loop for a coordinator."""

    statuses: Final[tuple[str, ...]] = STATUSES
    event_types: Final[tuple[str, ...]] = EVENT_TYPES

    def __init__(self, coordinator: Any) -> None:
        self._coordinator = coordinator
        self._status: str = STATUS_CONNECTING
        self._connections: int = 0
        self._reconnects: int = 0
        self._failures: int = 0
        self._duplicates: int = 0
        self._events: int = 0
        self._last_event: str | None = None
        self._last_outcome: str | None = None
        self._listeners: set[Callable[[], None]] = set()
        self._event_listeners: set[Callable[[str], None]] = set()
        self._running: bool = False

    @property
    def status(self) -> str:
        """Return the current fixed status label."""
        return self._status

    def listen(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Subscribe to status and stat changes (never fired per heartbeat)."""
        self._listeners.add(callback)
        return lambda: self._listeners.discard(callback)

    def listen_event(self, callback: Callable[[str], None]) -> Callable[[], None]:
        """Subscribe to published active event names."""
        self._event_listeners.add(callback)
        return lambda: self._event_listeners.discard(callback)

    def snapshot(self) -> dict[str, str | int | None]:
        """Return a fresh plain dictionary of anonymous statistics only."""
        return {
            "status": self._status,
            "connections": self._connections,
            "reconnects": self._reconnects,
            "failures": self._failures,
            "duplicates": self._duplicates,
            "events": self._events,
            "last_event": self._last_event,
            "last_outcome": self._last_outcome,
        }

    def _notify_listeners(self) -> None:
        for listener in tuple(self._listeners):
            if listener in self._listeners:
                listener()

    def _notify_event_listeners(self, event: str) -> None:
        for listener in tuple(self._event_listeners):
            if listener in self._event_listeners:
                listener(event)

    def _set_status(self, status: str) -> None:
        if self._status != status:
            self._status = status
            self._notify_listeners()

    async def _observe_once(self) -> tuple[str, bool]:
        """Scope callbacks, fingerprints and timing to this connection alone."""
        counts = dict.fromkeys(COUNT_KEYS, 0)
        dedup: dict[tuple[str, bytes], float] = {}
        active = True
        opened = False
        opened_at = 0.0
        saw_live = False

        def on_open() -> None:
            nonlocal opened, opened_at
            if not active or opened:
                return
            opened = True
            opened_at = monotonic()
            self._connections += 1
            if self._connections > 1:
                self._reconnects += 1
            self._status = STATUS_LISTENING
            self._notify_listeners()

        def on_live(key: str, digest: bytes) -> None:
            nonlocal saw_live
            if not active:
                return
            event = _LIVE_EVENT_MAP.get(key)
            if event is None:
                return
            if type(digest) is not bytes or len(digest) != _DIGEST_LEN:
                return

            saw_live = True
            now = monotonic()
            # Dict preserves insertion order of first-seen timestamps.
            while dedup:
                oldest_key = next(iter(dedup))
                if now - dedup[oldest_key] > DEDUP_WINDOW_SECONDS:
                    del dedup[oldest_key]
                else:
                    break

            cache_key = (event, digest)
            first_seen = dedup.get(cache_key)
            if first_seen is not None and now - first_seen <= DEDUP_WINDOW_SECONDS:
                self._duplicates += 1
                self._notify_listeners()
                return

            if len(dedup) >= MAX_DEDUP_ENTRIES:
                del dedup[next(iter(dedup))]
            dedup[cache_key] = now

            self._events += 1
            self._last_event = event
            self._notify_event_listeners(event)
            self._notify_listeners()

        try:
            outcome = await observe_stream(
                self._coordinator.axpro,
                counts,
                extended=True,
                on_open=on_open,
                on_live=on_live,
            )
            # A zero-part EOF after valid HTTP multipart headers can
            # be transient. Keep preflight rejections terminal.
            if opened and outcome == "invalid":
                outcome = "connection_error"
            elif outcome not in OUTCOMES:
                outcome = "invalid"
        except asyncio.CancelledError:
            raise
        except Exception:
            outcome = "connection_error"
        finally:
            active = False
            dedup.clear()

        ended_at = monotonic()
        healthy = (
            opened
            and outcome in _HEALTHY_OUTCOMES
            and (ended_at - opened_at) >= HEALTHY_MIN_SECONDS
            and _has_useful_traffic(counts, saw_live)
        )
        return outcome, healthy

    async def run(self) -> None:
        """Run one connection at a time until terminal stop or cancellation."""
        if self._running:
            raise RuntimeError("LiveStream is already running")
        if self._status in _TERMINAL_STATUSES:
            return

        self._running = True
        retry_index = 0
        try:
            while True:
                if not bool(getattr(self._coordinator, "last_update_success", False)):
                    self._set_status(STATUS_RETRYING)
                    await sleep(COORDINATOR_PAUSE_SECONDS)
                    continue

                self._set_status(STATUS_CONNECTING)
                outcome, healthy = await self._observe_once()
                self._last_outcome = outcome

                if outcome == "auth_required":
                    self._failures += 1
                    self._status = STATUS_AUTH_REQUIRED
                    self._notify_listeners()
                    return

                if outcome in _UNSUPPORTED_OUTCOMES:
                    self._failures += 1
                    self._status = STATUS_UNSUPPORTED
                    self._notify_listeners()
                    return

                if healthy:
                    retry_index = 0
                    if bool(getattr(self._coordinator, "last_update_success", False)):
                        self._status = STATUS_CONNECTING
                        self._notify_listeners()
                        await sleep(HEALTHY_RECONNECT_SECONDS)
                    else:
                        self._status = STATUS_RETRYING
                        self._notify_listeners()
                        await sleep(COORDINATOR_PAUSE_SECONDS)
                    continue

                self._failures += 1
                delay = BACKOFF_SECONDS[retry_index]
                if retry_index < len(BACKOFF_SECONDS) - 1:
                    retry_index += 1
                self._status = STATUS_RETRYING
                self._notify_listeners()
                await sleep(delay)
        except asyncio.CancelledError:
            if self._status not in _TERMINAL_STATUSES and self._status != STATUS_STOPPED:
                self._status = STATUS_STOPPED
                self._notify_listeners()
            raise
        finally:
            self._running = False
