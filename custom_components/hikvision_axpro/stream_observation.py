"""One manually requested, read-only event sample per panel at a time."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from time import monotonic

from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .stream_probe import (
    COUNT_KEYS, EXTENDED_DURATION_SECONDS, MAX_DURATION_SECONDS, OUTCOMES, observe_stream,
)
from .stream_summary import StreamSummary

_GATE = f"{DOMAIN}.stream_gate"
_COOLDOWN = 300


@dataclass
class _Gate:
    """HA-wide limit. Keep the cooldown across config entry reloads."""

    active: asyncio.Task | None = None
    next_start: dict[str, float] = field(default_factory=dict)


class StreamObservation:
    """Keep local results independent from polling and all control services."""

    statuses = ("idle", "running", "stopped", *OUTCOMES)

    def __init__(self, hass, entry, coordinator) -> None:
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._gate = hass.data.setdefault(_GATE, _Gate())
        self._task: asyncio.Task | None = None
        self._closed = False
        self._started = 0.0
        self._elapsed: int | None = None
        self._extended = False
        self._summary = StreamSummary()
        self._listeners: set[Callable[[], None]] = set()
        self.status = "idle"
        self._counts = dict.fromkeys(COUNT_KEYS, 0)

    def counts(self) -> dict[str, int]:
        """Only fixed keys and plain non-negative counters leave this object."""
        return {
            key: value for key in COUNT_KEYS
            if type(value := self._counts.get(key)) is int and value >= 0
        }

    def listen(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(callback)
        return lambda: self._listeners.discard(callback)

    def _publish(self, status: str) -> None:
        self.status = status
        for listener in tuple(self._listeners):
            listener()

    def _elapsed_ms(self) -> int:
        return round((monotonic() - self._started) * 1000)

    def report(self) -> dict:
        """Return a fresh anonymous copy even while the observation is in progress."""
        return {
            "status": self.status,
            "counts": self.counts(),
            "limit_seconds": EXTENDED_DURATION_SECONDS if self._extended else int(MAX_DURATION_SECONDS),
            "elapsed_ms": self._elapsed if self._elapsed is not None else self._elapsed_ms(),
            **self._summary.snapshot(),
        }

    def _message(self, key: str, flags: frozenset[str]) -> None:
        # Publish each new category immediately, leaving repeats to normal HA
        # updates and the final report. No notification triggers a panel read.
        if self._summary.record_message(key, flags, self._elapsed_ms()) and not self._closed:
            self._publish("running")

    def _poll(self) -> None:
        self._summary.record_poll(self._coordinator, self._elapsed_ms())

    def start(self, *, extended: bool = False) -> None:
        """Reserve the slot before yielding to the event loop."""
        gate = self._gate
        if self._closed or not self._coordinator.last_update_success:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="stream_unavailable"
            )
        if gate.active is not None and not gate.active.done():
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="stream_busy"
            )
        now = monotonic()
        entry_id = self._entry.entry_id
        if now < gate.next_start.get(entry_id, 0):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="stream_cooldown"
            )
        self._started = now
        self._elapsed = None
        self._extended = extended
        self._summary = StreamSummary()
        self._task = gate.active = self._entry.async_create_background_task(
            self._hass, self._run(), "AX Pro event observation", eager_start=False
        )
        gate.next_start = {k: t for k, t in gate.next_start.items() if t > now}
        gate.next_start[entry_id] = now + _COOLDOWN
        self._counts = dict.fromkeys(COUNT_KEYS, 0)
        self._publish("running")

    async def _run(self) -> None:
        unsubscribe = self._coordinator.async_add_listener(self._poll)
        try:
            result = await observe_stream(
                self._coordinator.axpro, self._counts,
                extended=self._extended, on_message=self._message,
            )
            if result not in OUTCOMES:
                result = "invalid"
        except asyncio.CancelledError:
            raise
        except Exception:  # Never log an exception containing a device URL or response.
            result = "connection_error"
        finally:
            unsubscribe()
            self._elapsed = self._elapsed_ms()
        if not self._closed:
            self._publish(result)

    async def stop(self) -> None:
        """End this entry's connection and preserve the sample, including early stops."""
        task = self._task
        if task is None or task.done() or self._closed:
            return
        if not task.cancelling():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if self._task is task and not self._closed and self.status == "running":
            if self._elapsed is None:
                self._elapsed = self._elapsed_ms()
            self._publish("stopped")

    async def close(self) -> None:
        """Wait for socket cleanup before allowing another sample."""
        self._closed = True
        self._listeners.clear()
        if self._task is not None and not self._task.done():
            if not self._task.cancelling():
                self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
