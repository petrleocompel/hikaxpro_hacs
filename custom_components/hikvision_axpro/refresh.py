"""Private state for a single status read in the executor."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event
from time import monotonic_ns
from typing import TypeVar

from homeassistant.components.alarm_control_panel import AlarmControlPanelState

from .model import (
    ExtensionModule, Keypad, OutputStatusFull, Remote, Repeater, Siren, SubSys,
    Zone, ZonesResponse,
)

_T = TypeVar("_T")

READ_SECTIONS: tuple[str, ...] = (
    "areas",
    "zones",
    "peripherals",
    "host",
    "ac_power",
    "hub_batteries",
)


@dataclass(slots=True, repr=False)
class StatusSnapshot:
    """Keep the entire result private until the awaiting refresh accepts it."""

    sub_systems: dict[int, SubSys]
    state: AlarmControlPanelState | None
    zone_status: ZonesResponse
    zones: dict[int, Zone]
    relays_status: dict[int, OutputStatusFull]
    sirens: dict[int, Siren]
    keypads: dict[int, Keypad]
    repeaters: dict[int, Repeater]
    extensions: dict[int, ExtensionModule]
    remotes: dict[int, Remote]
    host_status: dict | None
    host_status_node: dict | None
    ac_power_status: dict | None
    hub_batteries: list[dict]
    poll_comparison: dict[str, str]
    ac_sources: dict[str, str]
    read_ms: dict[str, int]
    duration_ms: int


@dataclass(slots=True)
class StatusRead:
    """Measure logical client calls and stop between them on cancellation."""

    stopped: Event = field(default_factory=Event)
    read_ms: dict[str, int] = field(default_factory=dict)

    def checkpoint(self) -> None:
        if self.stopped.is_set():
            raise TimeoutError

    def call(self, section: str, read: Callable[[], _T]) -> _T:
        self.checkpoint()
        start = monotonic_ns()
        try:
            return read()
        finally:
            self.read_ms[section] = (monotonic_ns() - start) // 1_000_000
