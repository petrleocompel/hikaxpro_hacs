"""Deterministic offline tests for Alpha 13 arming summary aggregation and EventEntity.

No network, panels, private data, real sleeps, or real Home Assistant instance.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.event import EventExtraStoredData
from homeassistant.core import State
from homeassistant.helpers.restore_state import RestoreEntity

from custom_components.hikvision_axpro import arming_summary
from custom_components.hikvision_axpro import event as event_platform
from custom_components.hikvision_axpro import live_stream
from custom_components.hikvision_axpro.arming_summary import (
    MAX_BURST_AREAS,
    MAX_BURST_SECONDS,
    SILENCE_FLUSH_SECONDS,
    ArmingSummary,
    ArmingSummaryAggregator,
)
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DATA_LIVE, DOMAIN
from custom_components.hikvision_axpro.event import (
    HikArmingSummaryEvent,
    HikLastZoneAlarmEvent,
    HikPanelEvent,
    HikZoneAlarmEvent,
)
from custom_components.hikvision_axpro.live_stream import (
    EVENT_ARM_AND_DISARM,
    EVENT_ZONE_ALARM_TAMPER,
    STATUS_STOPPED,
    LiveStream,
)
from custom_components.hikvision_axpro.model import Zone


class _FakeHandle:
    def __init__(self, when: float, callback: Callable[[], None]) -> None:
        self.when = when
        self.callback = callback
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class _FakeLoop:
    """Deterministic monotonic clock + single-threaded timer queue."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.handles: list[_FakeHandle] = []

    def time(self) -> float:
        return self.now

    def call_at(self, when: float, callback: Callable[[], None]) -> _FakeHandle:
        handle = _FakeHandle(when, callback)
        self.handles.append(handle)
        return handle

    @property
    def active_handles(self) -> list[_FakeHandle]:
        return [h for h in self.handles if not h.cancelled]

    def advance(self, seconds: float, *, fire: bool = True) -> None:
        target = self.now + seconds
        if not fire:
            self.now = target
            return
        while True:
            due = [h for h in self.handles if not h.cancelled and h.when <= target]
            if not due:
                break
            due.sort(key=lambda h: h.when)
            nxt = due[0]
            self.now = max(self.now, nxt.when)
            nxt.cancelled = True
            nxt.callback()
        self.now = target


class _StrictClient:
    """Client stub that fails if any attribute or network method is touched."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"Unexpected client access: {name}")


@dataclass(frozen=True)
class _Details:
    zone_id: int | None = None
    area_id: int | None = None
    direction: str | None = None
    arming_mode: str | None = None


def _digest(seed: int) -> bytes:
    return bytes([(seed + i) % 256 for i in range(16)])


def _zone(zone_id: int, name: str = "Synthetic Zone") -> Zone:
    return Zone.from_dict(
        {
            "id": zone_id,
            "name": name,
            "status": "online",
            "detectorType": "passiveInfraredDetector",
            "model": "0x00001",
            "version": "V1.0.0",
        }
    )


def _make_coordinator(
    *,
    zones: dict[int, Any] | None = None,
    sub_systems: dict[int, Any] | None = None,
    last_update_success: bool = True,
    device_name: str = "AX Pro",
    mac: str = "00:11:22:33:44:55",
) -> tuple[SimpleNamespace, list[Any]]:
    listeners: list[Any] = []
    zone_map = dict(zones or {})
    zone_rows = [
        SimpleNamespace(zone=SimpleNamespace(id=zid, name="Synthetic Zone"))
        for zid in zone_map
        if type(zid) is int
    ]

    def add_listener(cb: Any) -> Any:
        listeners.append(cb)
        return lambda: listeners.remove(cb) if cb in listeners else None

    coordinator = SimpleNamespace(
        axpro=_StrictClient(),
        last_update_success=last_update_success,
        state="disarmed",
        zones=zone_map,
        devices={},
        sub_systems=dict(sub_systems or {}),
        zone_status=SimpleNamespace(zone_list=zone_rows),
        device_name=device_name,
        mac=mac,
        async_add_listener=add_listener,
        async_request_refresh=AsyncMock(),
    )
    return coordinator, listeners


def _attach_entity(
    entity: Any,
    *,
    loop: _FakeLoop | None = None,
    last_state: State | None = None,
    last_extra: Any = None,
) -> tuple[list[tuple[str | None, dict[str, Any]]], list[Any]]:
    """Attach an EventEntity with optional deterministic loop and restore stubs."""
    history: list[tuple[str | None, dict[str, Any]]] = []
    removals: list[Any] = []
    if loop is not None:
        entity.hass = SimpleNamespace(loop=loop)
    entity.async_write_ha_state = lambda: history.append(
        (entity.state, dict(entity.state_attributes))
    )
    entity.async_on_remove = removals.append
    if last_state is not None or last_extra is not None:
        entity.async_get_last_state = AsyncMock(return_value=last_state)
        entity.async_get_last_extra_data = AsyncMock(return_value=last_extra)
        with patch.object(RestoreEntity, "async_internal_added_to_hass", new=AsyncMock()):
            asyncio.run(entity.async_internal_added_to_hass())
    asyncio.run(entity.async_added_to_hass())
    return history, removals


@contextmanager
def _patched_live_runtime(loop: _FakeLoop, fake_observe: Any):
    async def fake_sleep(seconds: float) -> None:
        loop.advance(seconds)

    with (
        patch.object(live_stream, "monotonic", side_effect=loop.time),
        patch.object(live_stream, "sleep", side_effect=fake_sleep),
        patch.object(live_stream, "observe_stream", side_effect=fake_observe),
    ):
        yield


def test_module_contract_constants_and_no_logging() -> None:
    assert "logging" not in vars(arming_summary)
    assert "logging" not in vars(event_platform)
    assert SILENCE_FLUSH_SECONDS == 1.5
    assert MAX_BURST_SECONDS == 10.0
    assert MAX_BURST_AREAS == 256

    summary = ArmingSummary(direction="arm", area_ids=(0, 3), arming_mode="away")
    assert summary.area_count == 2
    assert not hasattr(summary, "__dict__")
    with pytest.raises(FrozenInstanceError):
        summary.direction = "disarm"  # type: ignore[misc]

    attrs = summary.to_attributes(1)
    assert attrs == {
        "sequence": 1,
        "area_ids": [0, 3],
        "area_count": 2,
        "arming_mode": "away",
    }
    attrs["area_ids"].append(99)  # type: ignore[union-attr]
    assert summary.to_attributes(2)["area_ids"] == [0, 3]

    no_mode = ArmingSummary(direction="disarm", area_ids=(0,))
    assert no_mode.to_attributes(3) == {
        "sequence": 3,
        "area_ids": [0],
        "area_count": 1,
    }


def test_live_only_gating_and_entity_metadata() -> None:
    coordinator, _ = _make_coordinator(sub_systems={0: SimpleNamespace(id=0)})
    registry = Mock()

    # Non-live mode: no entities created.
    added_off: list[Any] = []
    entry_off = SimpleNamespace(entry_id="entry-off", async_on_unload=lambda cb: None)
    hass_off = SimpleNamespace(data={DOMAIN: {"entry-off": {DATA_COORDINATOR: coordinator}}})
    with patch.object(event_platform.dr, "async_get", return_value=registry):
        asyncio.run(event_platform.async_setup_entry(hass_off, entry_off, added_off.extend))
    assert added_off == []

    # Live mode: exactly one hub HikArmingSummaryEvent on existing hub device.
    live = LiveStream(coordinator)
    added_on: list[Any] = []
    entry_on = SimpleNamespace(entry_id="entry-live", async_on_unload=lambda cb: None)
    hass_on = SimpleNamespace(
        data={DOMAIN: {"entry-live": {DATA_COORDINATOR: coordinator, DATA_LIVE: live}}}
    )
    with patch.object(event_platform.dr, "async_get", return_value=registry):
        asyncio.run(event_platform.async_setup_entry(hass_on, entry_on, added_on.extend))

    summaries = [e for e in added_on if isinstance(e, HikArmingSummaryEvent)]
    assert len(summaries) == 1
    entity = summaries[0]
    assert entity.unique_id == "entry-live-arming-summary"
    assert entity.entity_id == "event.ax_pro_arming_summary"
    assert entity.translation_key == "arming_summary"
    assert entity.device_info == {"identifiers": {(DOMAIN, coordinator.mac)}}
    assert entity.event_types == ["arm", "disarm"]
    assert entity.has_entity_name is True
    assert entity.should_poll is False
    assert entity.entity_registry_enabled_default is True
    assert entity.state is None


def test_seventeen_area_burst_id_zero_and_fresh_optional_mode() -> None:
    loop = _FakeLoop(start=0.0)
    sub_systems = {i: SimpleNamespace(id=i, name=f"Secret Area {i}") for i in range(17)}
    coordinator, _ = _make_coordinator(sub_systems=sub_systems)
    live = LiveStream(coordinator)
    entity = HikArmingSummaryEvent(coordinator, "entry-1", live)
    hist, rems = _attach_entity(entity, loop=loop)

    # Deliver 17 distinct areas (0..16) out of order over 2.0s (0.125s apart, exact binary float).
    order = [16, 0, 15, 1, 14, 2, 13, 3, 12, 4, 11, 5, 10, 6, 9, 7, 8]
    for index, area_id in enumerate(order):
        if index > 0:
            loop.advance(0.125)
        entity._receive(
            EVENT_ARM_AND_DISARM,
            {
                "area_id": area_id,
                "direction": "arm",
                "arming_mode": "away",
                "name": f"Secret Area {area_id}",
                "sequence": 999,
            },
        )
        assert len(loop.active_handles) == 1

    # Not flushed yet before 1.5s silence (at t=2.0, deadline is 3.5).
    loop.advance(1.25)
    assert hist == []

    # Flushes at exactly 1.5s silence since last report (t=3.5).
    loop.advance(0.25)
    assert len(hist) == 1
    assert hist[0][1] == {
        "event_type": "arm",
        "sequence": 1,
        "area_ids": list(range(17)),
        "area_count": 17,
        "arming_mode": "away",
    }
    assert loop.active_handles == []

    # Subsequent disarm without arming_mode must omit stale arming_mode.
    entity._receive(EVENT_ARM_AND_DISARM, {"area_id": 65535, "direction": "disarm"})
    loop.advance(0.25)
    entity._receive(EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "disarm"})
    loop.advance(1.5)
    assert len(hist) == 2
    assert hist[1][1] == {
        "event_type": "disarm",
        "sequence": 2,
        "area_ids": [0, 65535],
        "area_count": 2,
    }
    assert "arming_mode" not in hist[1][1]
    assert "Secret" not in str(hist)

    # Automatic mode works for arm as well as disarm.
    entity._receive(
        EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "arm", "arming_mode": "automatic"}
    )
    loop.advance(1.5)
    assert hist[2][1] == {
        "event_type": "arm",
        "sequence": 3,
        "area_ids": [0],
        "area_count": 1,
        "arming_mode": "automatic",
    }

    for rem in rems:
        rem()


def test_deadlines_ten_second_cap_and_elapsed_deadline_on_new_data() -> None:
    loop = _FakeLoop(start=100.0)
    published: list[ArmingSummary] = []
    agg = ArmingSummaryAggregator(published.append, lambda: loop)

    # Continuous reports every 1.0s: silence extends until capped at first_at + 10.0.
    for i in range(10):
        agg.handle_report({"area_id": i, "direction": "arm", "arming_mode": "stay"})
        assert len(loop.active_handles) == 1
        if i < 9:
            loop.advance(1.0)
    # At t=109.0, deadline is capped at 110.0 (not 110.5).
    assert loop.active_handles[0].when == pytest.approx(110.0)

    # Another report at t=109.5 keeps the same single timer at 110.0 without churn.
    handle_at_9 = loop.active_handles[0]
    loop.advance(0.5)
    agg.handle_report({"area_id": 10, "direction": "arm", "arming_mode": "stay"})
    assert loop.active_handles == [handle_at_9]
    assert published == []

    # Clock reaches 110.0 BEFORE timer fires (simulated loop lag): new data must flush first.
    loop.advance(0.5, fire=False)
    agg.handle_report({"area_id": 11, "direction": "arm", "arming_mode": "stay"})
    assert published == [
        ArmingSummary("arm", tuple(range(11)), "stay"),
    ]
    # Old handle was cancelled; invoking its callback manually must be a no-op.
    assert handle_at_9.cancelled is True
    handle_at_9.callback()
    assert len(published) == 1
    assert len(loop.active_handles) == 1
    assert loop.active_handles[0].when == pytest.approx(111.5)

    # Silence deadline elapsed on new data before timer fires: flushes [11], starts [12].
    stale_handle = loop.active_handles[0]
    loop.advance(1.5, fire=False)
    agg.handle_report({"area_id": 12, "direction": "arm", "arming_mode": "stay"})
    assert published == [
        ArmingSummary("arm", tuple(range(11)), "stay"),
        ArmingSummary("arm", (11,), "stay"),
    ]
    assert stale_handle.cancelled is True
    stale_handle.callback()
    assert len(published) == 2

    loop.advance(1.5)
    assert published == [
        ArmingSummary("arm", tuple(range(11)), "stay"),
        ArmingSummary("arm", (11,), "stay"),
        ArmingSummary("arm", (12,), "stay"),
    ]
    assert loop.active_handles == []


def test_bound_to_256_distinct_areas() -> None:
    loop = _FakeLoop(start=10.0)
    published: list[ArmingSummary] = []
    agg = ArmingSummaryAggregator(published.append, lambda: loop)

    for area_id in range(255):
        agg.handle_report({"area_id": area_id, "direction": "arm", "arming_mode": "away"})
    assert published == []
    assert agg.has_pending is True
    assert len(loop.active_handles) == 1

    # 256th distinct area hits the cap and flushes immediately with 256 areas.
    agg.handle_report({"area_id": 255, "direction": "arm", "arming_mode": "away"})
    assert len(published) == 1
    assert published[0] == ArmingSummary("arm", tuple(range(256)), "away")
    assert published[0].area_count == 256
    assert agg.has_pending is False
    assert loop.active_handles == []

    # 257th starts a fresh burst.
    agg.handle_report({"area_id": 256, "direction": "arm", "arming_mode": "away"})
    loop.advance(1.5)
    assert len(published) == 2
    assert published[1] == ArmingSummary("arm", (256,), "away")


def test_flush_before_repeated_area_direction_or_mode_change() -> None:
    loop = _FakeLoop(start=50.0)
    published: list[ArmingSummary] = []
    agg = ArmingSummaryAggregator(published.append, lambda: loop)

    # Repeated area flushes previous before starting new burst.
    agg.handle_report({"area_id": 2, "direction": "arm", "arming_mode": "away"})
    agg.handle_report({"area_id": 1, "direction": "arm", "arming_mode": "away"})
    agg.handle_report({"area_id": 2, "direction": "arm", "arming_mode": "away"})
    assert published == [ArmingSummary("arm", (1, 2), "away")]

    # Mode change (away -> stay) flushes previous before starting new burst.
    agg.handle_report({"area_id": 3, "direction": "arm", "arming_mode": "stay"})
    assert published[-1] == ArmingSummary("arm", (2,), "away")

    # Direction change (arm -> disarm) flushes previous before starting new burst.
    agg.handle_report({"area_id": 4, "direction": "disarm"})
    assert published[-1] == ArmingSummary("arm", (3,), "stay")

    # Optional mode change (None -> automatic -> None) flushes each time.
    agg.handle_report({"area_id": 5, "direction": "disarm", "arming_mode": "automatic"})
    assert published[-1] == ArmingSummary("disarm", (4,), None)

    agg.handle_report({"area_id": 6, "direction": "disarm"})
    assert published[-1] == ArmingSummary("disarm", (5,), "automatic")

    loop.advance(1.5)
    assert published[-1] == ArmingSummary("disarm", (6,), None)
    assert len(published) == 6
    assert loop.active_handles == []


def test_invalid_records_flush_previous_without_inclusion_and_panel_event_handles() -> None:
    loop = _FakeLoop(start=20.0)
    coordinator, _ = _make_coordinator(sub_systems={0: SimpleNamespace(id=0), 1: SimpleNamespace(id=1)})
    live = LiveStream(coordinator)
    panel = HikPanelEvent(coordinator, "entry-1", live)
    summary = HikArmingSummaryEvent(coordinator, "entry-1", live)

    panel_hist, panel_rems = _attach_entity(panel, loop=loop)
    sum_hist, sum_rems = _attach_entity(summary, loop=loop)

    invalid_payloads: list[Any] = [
        None,
        "bad",
        {"direction": "arm", "arming_mode": "away"},  # missing area_id
        {"area_id": False, "direction": "arm", "arming_mode": "away"},
        {"area_id": True, "direction": "arm", "arming_mode": "away"},
        {"area_id": -1, "direction": "arm", "arming_mode": "away"},
        {"area_id": 65536, "direction": "arm", "arming_mode": "away"},
        {"area_id": "0", "direction": "arm", "arming_mode": "away"},
        {"area_id": 0.0, "direction": "arm", "arming_mode": "away"},
        {"area_id": 1},  # missing direction
        {"area_id": 1, "direction": "unknown"},
        {"area_id": 1, "direction": "ARM"},
        {"area_id": 1, "direction": 1},
        {"area_id": 1, "direction": "arm", "arming_mode": "invalid"},
        {"area_id": 1, "direction": "arm", "arming_mode": ""},
        {"area_id": 1, "direction": "arm", "arming_mode": None},
        {"area_id": 1, "direction": "arm", "arming_mode": True},
        {"area_id": 1, "direction": "arm", "arming_mode": 3401},
    ]

    for idx, bad in enumerate(invalid_payloads, start=1):
        # Start a valid pending burst, then feed invalid record.
        summary._receive(EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "arm", "arming_mode": "away"})
        assert len(sum_hist) == idx - 1
        assert len(loop.active_handles) == 1

        summary._receive(EVENT_ARM_AND_DISARM, bad)
        # Invalid record flushed previous burst and was NOT included.
        assert len(sum_hist) == idx
        assert sum_hist[-1][1] == {
            "event_type": "arm",
            "sequence": idx,
            "area_ids": [0],
            "area_count": 1,
            "arming_mode": "away",
        }
        assert loop.active_handles == []

    # Invalid record with no pending burst produces nothing.
    summary._receive(EVENT_ARM_AND_DISARM, {"area_id": 1})
    assert len(sum_hist) == len(invalid_payloads)

    # Through LiveStream: unresolved area and unknown direction flush previous on summary,
    # while HikPanelEvent still receives and emits them immediately.
    async def fake_observe(client, counts, *, extended, on_open, on_live):
        on_open()
        on_live("cid_arm_and_disarm", _digest(1), _Details(area_id=0, direction="arm", arming_mode="away"))
        # Unresolved area 99 (not in sub_systems) -> LiveStream omits area_id.
        on_live("cid_arm_and_disarm", _digest(2), _Details(area_id=99, direction="arm", arming_mode="away"))
        # Next valid burst.
        on_live("cid_arm_and_disarm", _digest(3), _Details(area_id=1, direction="disarm"))
        # Unknown direction -> LiveStream omits direction.
        on_live("cid_arm_and_disarm", _digest(4), _Details(area_id=1, direction=None))
        return "auth_required"

    before_count = len(sum_hist)
    with _patched_live_runtime(loop, fake_observe):
        asyncio.run(live.run())

    assert len(panel_hist) == 4
    assert [a for _, a in sum_hist[before_count:]] == [
        {"event_type": "arm", "sequence": before_count + 1, "area_ids": [0], "area_count": 1, "arming_mode": "away"},
        {"event_type": "disarm", "sequence": before_count + 2, "area_ids": [1], "area_count": 1},
    ]

    for rem in (*panel_rems, *sum_rems):
        rem()


def test_zone_events_ignored_without_delaying_existing_entities() -> None:
    loop = _FakeLoop(start=10.0)
    coordinator, _ = _make_coordinator(
        zones={0: _zone(0, "Front Door")},
        sub_systems={0: SimpleNamespace(id=0), 1: SimpleNamespace(id=1)},
    )
    live = LiveStream(coordinator)
    panel = HikPanelEvent(coordinator, "entry-1", live)
    hub_last = HikLastZoneAlarmEvent(coordinator, "entry-1", live)
    zone0 = HikZoneAlarmEvent(coordinator, _zone(0), "entry-1", live)
    summary = HikArmingSummaryEvent(coordinator, "entry-1", live)

    panel_hist, p_rems = _attach_entity(panel, loop=loop)
    hub_hist, h_rems = _attach_entity(hub_last, loop=loop)
    z0_hist, z_rems = _attach_entity(zone0, loop=loop)
    sum_hist, s_rems = _attach_entity(summary, loop=loop)

    async def fake_observe(client, counts, *, extended, on_open, on_live):
        on_open()
        on_live("cid_arm_and_disarm", _digest(1), _Details(area_id=0, direction="arm", arming_mode="away"))
        # Panel entity already emitted immediately; summary is still buffering.
        assert len(panel_hist) == 1
        assert len(sum_hist) == 0

        # Zone alarm arrives mid-burst at +0.6s: must emit immediately on zone entities
        # and must neither flush nor extend the arming summary timer.
        loop.advance(0.6)
        on_live("cid_zone_alarm_tamper", _digest(2), _Details(zone_id=0, area_id=0))
        assert len(panel_hist) == 2
        assert len(hub_hist) == 1
        assert len(z0_hist) == 1
        assert len(sum_hist) == 0
        assert loop.active_handles[0].when == pytest.approx(11.5)

        # Unknown event type also ignored completely.
        summary._receive("other_event", {"area_id": 1, "direction": "disarm"})
        assert len(sum_hist) == 0
        assert loop.active_handles[0].when == pytest.approx(11.5)

        # Second arm report at +0.4s (t=11.0) joins area 0 in same burst.
        loop.advance(0.4)
        on_live("cid_arm_and_disarm", _digest(3), _Details(area_id=1, direction="arm", arming_mode="away"))
        assert len(panel_hist) == 3
        assert len(sum_hist) == 0

        # Advance 1.5s silence -> publishes combined [0, 1] summary.
        loop.advance(1.5)
        assert len(sum_hist) == 1
        assert sum_hist[0][1] == {
            "event_type": "arm",
            "sequence": 1,
            "area_ids": [0, 1],
            "area_count": 2,
            "arming_mode": "away",
        }
        return "auth_required"

    with _patched_live_runtime(loop, fake_observe):
        asyncio.run(live.run())

    assert coordinator.state == "disarmed"
    coordinator.async_request_refresh.assert_not_called()

    for rem in (*p_rems, *h_rems, *z_rems, *s_rems):
        rem()


def test_upstream_duplicate_filtering_does_not_split_burst_or_change_counts() -> None:
    loop = _FakeLoop(start=5.0)
    coordinator, _ = _make_coordinator(
        sub_systems={0: SimpleNamespace(id=0), 1: SimpleNamespace(id=1)},
    )
    live = LiveStream(coordinator)
    summary = HikArmingSummaryEvent(coordinator, "entry-1", live)
    sum_hist, rems = _attach_entity(summary, loop=loop)

    async def fake_observe(client, counts, *, extended, on_open, on_live):
        on_open()
        on_live("cid_arm_and_disarm", _digest(1), _Details(area_id=0, direction="arm", arming_mode="away"))
        # Upstream duplicate within 0.25s dedup window: filtered by LiveStream,
        # triggers live.listen while still listening, must NOT split or flush burst!
        loop.advance(0.1)
        on_live("cid_arm_and_disarm", _digest(1), _Details(area_id=0, direction="arm", arming_mode="away"))
        assert sum_hist == []

        loop.advance(0.1)
        on_live("cid_arm_and_disarm", _digest(2), _Details(area_id=1, direction="arm", arming_mode="away"))
        loop.advance(1.5)
        assert len(sum_hist) == 1
        assert sum_hist[0][1] == {
            "event_type": "arm",
            "sequence": 1,
            "area_ids": [0, 1],
            "area_count": 2,
            "arming_mode": "away",
        }
        return "auth_required"

    with _patched_live_runtime(loop, fake_observe):
        asyncio.run(live.run())

    snap = live.snapshot()
    assert snap["events"] == 2
    assert snap["duplicates"] == 1
    assert live.detail_counts() == {
        "zone_matched": 0,
        "zone_unresolved": 0,
        "arm": 2,
        "disarm": 0,
        "direction_unknown": 0,
    }
    assert coordinator.state == "disarmed"
    coordinator.async_request_refresh.assert_not_called()

    for rem in rems:
        rem()


def test_stream_transitions_reconnect_terminal_and_never_combine_across_connections() -> None:
    loop = _FakeLoop(start=10.0)
    coordinator, _ = _make_coordinator(
        sub_systems={
            0: SimpleNamespace(id=0),
            1: SimpleNamespace(id=1),
            2: SimpleNamespace(id=2),
            3: SimpleNamespace(id=3),
        },
    )
    live = LiveStream(coordinator)
    summary = HikArmingSummaryEvent(coordinator, "entry-1", live)
    sum_hist, rems = _attach_entity(summary, loop=loop)

    attempt = 0

    async def fake_observe(client, counts, *, extended, on_open, on_live):
        nonlocal attempt
        attempt += 1
        on_open()
        if attempt == 1:
            # Healthy disconnect after 61s while area 0 is pending -> must flush on leaving listening.
            loop.advance(live_stream.HEALTHY_MIN_SECONDS + 1)
            on_live("cid_arm_and_disarm", _digest(1), _Details(area_id=0, direction="arm", arming_mode="away"))
            assert len(sum_hist) == 0
            return "complete"
        if attempt == 2:
            # Must already have flushed conn 1 before conn 2 opened!
            assert len(sum_hist) == 1
            assert sum_hist[0][1]["area_ids"] == [0]
            # Unhealthy disconnect -> retrying -> must flush conn 2's area 1 immediately.
            on_live("cid_arm_and_disarm", _digest(2), _Details(area_id=1, direction="arm", arming_mode="away"))
            assert len(sum_hist) == 1
            return "connection_error"
        if attempt == 3:
            assert len(sum_hist) == 2
            assert sum_hist[1][1]["area_ids"] == [1]
            # Terminal unsupported -> must flush conn 3's area 2 immediately.
            on_live("cid_arm_and_disarm", _digest(3), _Details(area_id=2, direction="arm", arming_mode="away"))
            return "unsupported"
        return "auth_required"

    with _patched_live_runtime(loop, fake_observe):
        asyncio.run(live.run())

    assert [a for _, a in sum_hist] == [
        {"event_type": "arm", "sequence": 1, "area_ids": [0], "area_count": 1, "arming_mode": "away"},
        {"event_type": "arm", "sequence": 2, "area_ids": [1], "area_count": 1, "arming_mode": "away"},
        {"event_type": "arm", "sequence": 3, "area_ids": [2], "area_count": 1, "arming_mode": "away"},
    ]
    assert loop.active_handles == []
    assert live.status == live_stream.STATUS_UNSUPPORTED
    assert coordinator.state == "disarmed"
    coordinator.async_request_refresh.assert_not_called()

    for rem in rems:
        rem()


def test_auth_required_flushes_pending_immediately() -> None:
    loop = _FakeLoop(start=1.0)
    coordinator, _ = _make_coordinator(sub_systems={0: SimpleNamespace(id=0)})
    live = LiveStream(coordinator)
    summary = HikArmingSummaryEvent(coordinator, "entry-1", live)
    sum_hist, rems = _attach_entity(summary, loop=loop)

    async def fake_observe(client, counts, *, extended, on_open, on_live):
        on_open()
        on_live("cid_arm_and_disarm", _digest(1), _Details(area_id=0, direction="disarm"))
        assert sum_hist == []
        return "auth_required"

    with _patched_live_runtime(loop, fake_observe):
        asyncio.run(live.run())

    assert [a for _, a in sum_hist] == [
        {"event_type": "disarm", "sequence": 1, "area_ids": [0], "area_count": 1},
    ]
    assert loop.active_handles == []

    for rem in rems:
        rem()


def test_stopped_and_unload_cancel_and_drop_pending_without_phantom_events() -> None:
    # 1. Stream cancelled -> STATUS_STOPPED cancels timer and drops pending.
    loop = _FakeLoop(start=10.0)
    coordinator, _ = _make_coordinator(sub_systems={0: SimpleNamespace(id=0)})
    live = LiveStream(coordinator)
    summary = HikArmingSummaryEvent(coordinator, "entry-stop", live)
    sum_hist, rems = _attach_entity(summary, loop=loop)

    async def run_and_cancel() -> None:
        started = asyncio.Event()

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            on_open()
            on_live("cid_arm_and_disarm", _digest(1), _Details(area_id=0, direction="arm", arming_mode="away"))
            assert len(loop.active_handles) == 1
            started.set()
            await asyncio.Future()

        with _patched_live_runtime(loop, fake_observe):
            task = asyncio.create_task(live.run())
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run_and_cancel())
    assert live.status == STATUS_STOPPED
    assert sum_hist == []
    assert loop.active_handles == []

    # Advancing clock far past deadline produces zero phantom events.
    loop.advance(30.0)
    assert sum_hist == []
    # Stray report while stopped must not buffer or schedule a timer.
    summary._receive(EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "arm", "arming_mode": "away"})
    assert loop.active_handles == []
    assert sum_hist == []

    for rem in rems:
        rem()
    assert live._event_listeners == set()
    assert live._listeners == set()

    # 2. Entity removal / unload while pending cancels timer, drops pending, unsubscribes.
    loop2 = _FakeLoop(start=10.0)
    live2 = LiveStream(coordinator)
    summary2 = HikArmingSummaryEvent(coordinator, "entry-unload", live2)
    sum_hist2, rems2 = _attach_entity(summary2, loop=loop2)

    live2._notify_event_listeners(
        EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "arm", "arming_mode": "away"}
    )
    assert len(loop2.active_handles) == 1
    pending_handle = loop2.active_handles[0]
    assert sum_hist2 == []

    for rem in rems2:
        rem()
    assert pending_handle.cancelled is True
    assert loop2.active_handles == []
    assert live2._event_listeners == set()
    assert live2._listeners == set()

    # Advancing clock, invoking stale timer, or firing stream notifications -> zero callbacks!
    loop2.advance(30.0)
    pending_handle.callback()
    summary2._receive(EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "disarm"})
    summary2._on_stream_status()
    live2._notify_event_listeners(EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "disarm"})
    assert sum_hist2 == []
    assert loop2.active_handles == []


def test_entry_isolation_across_overlapping_areas_and_unload() -> None:
    loop = _FakeLoop(start=0.0)
    coord_a, _ = _make_coordinator(
        sub_systems={0: SimpleNamespace(id=0), 1: SimpleNamespace(id=1)},
        device_name="Panel A",
        mac="00:11:22:33:44:aa",
    )
    coord_b, _ = _make_coordinator(
        sub_systems={0: SimpleNamespace(id=0), 1: SimpleNamespace(id=1)},
        device_name="Panel B",
        mac="00:11:22:33:44:bb",
    )
    live_a = LiveStream(coord_a)
    live_b = LiveStream(coord_b)
    sum_a = HikArmingSummaryEvent(coord_a, "entry-a", live_a)
    sum_b = HikArmingSummaryEvent(coord_b, "entry-b", live_b)

    hist_a, rems_a = _attach_entity(sum_a, loop=loop)
    hist_b, rems_b = _attach_entity(sum_b, loop=loop)

    live_a._notify_event_listeners(
        EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "arm", "arming_mode": "away"}
    )
    loop.advance(0.5)
    live_b._notify_event_listeners(
        EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "disarm"}
    )
    assert hist_a == []
    assert hist_b == []

    # Removing entry A cancels and drops A's burst without disturbing entry B.
    for rem in rems_a:
        rem()
    assert live_a._event_listeners == set()
    assert live_a._listeners == set()
    assert len(live_b._event_listeners) == 1
    assert len(live_b._listeners) == 1

    # Entry B adds area 1 and flushes normally after silence.
    live_b._notify_event_listeners(
        EVENT_ARM_AND_DISARM, {"area_id": 1, "direction": "disarm"}
    )
    loop.advance(1.5)
    assert hist_a == []
    assert [a for _, a in hist_b] == [
        {"event_type": "disarm", "sequence": 1, "area_ids": [0, 1], "area_count": 2},
    ]

    for rem in rems_b:
        rem()
    assert loop.active_handles == []


def test_standard_event_entity_restore_semantics() -> None:
    loop = _FakeLoop(start=0.0)
    coordinator, _ = _make_coordinator(sub_systems={0: SimpleNamespace(id=0)})
    live = LiveStream(coordinator)
    entity = HikArmingSummaryEvent(coordinator, "entry-restore", live)

    restored_ts = "2026-01-02T03:04:05.678+00:00"
    restored_extra = EventExtraStoredData(
        "arm",
        {
            "sequence": 7,
            "area_ids": [1, 2],
            "area_count": 2,
            "arming_mode": "away",
        },
    )
    hist, rems = _attach_entity(
        entity,
        loop=loop,
        last_state=State(entity.entity_id, restored_ts),
        last_extra=restored_extra,
    )

    # Restored state stays untouched before any new live summary.
    assert hist == []
    assert entity.state == restored_ts
    assert entity.state_attributes == {
        "event_type": "arm",
        "sequence": 7,
        "area_ids": [1, 2],
        "area_count": 2,
        "arming_mode": "away",
    }

    # New live summary replaces restored attributes cleanly (fresh sequence, no stale arming_mode).
    live._notify_event_listeners(
        EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "disarm"}
    )
    loop.advance(1.5)
    assert len(hist) == 1
    assert hist[0][1] == {
        "event_type": "disarm",
        "sequence": 1,
        "area_ids": [0],
        "area_count": 1,
    }
    assert "arming_mode" not in hist[0][1]

    for rem in rems:
        rem()


def test_loop_resolution_without_hass_and_reentrant_close() -> None:
    coordinator, _ = _make_coordinator(sub_systems={0: SimpleNamespace(id=0)})
    live = LiveStream(coordinator)
    entity = HikArmingSummaryEvent(coordinator, "entry-loop", live)

    # Outside any running loop and without hass: returns None cleanly.
    assert entity._get_loop() is None

    # Inside a running loop without hass: falls back to asyncio.get_running_loop().
    async def check_running_loop() -> None:
        assert entity._get_loop() is asyncio.get_running_loop()

    asyncio.run(check_running_loop())

    # Re-entrant close during a flush before a new burst stops further buffering/timers.
    loop = _FakeLoop(start=0.0)
    published: list[ArmingSummary] = []

    def publish_and_close(summary: ArmingSummary) -> None:
        published.append(summary)
        agg.close()

    agg = ArmingSummaryAggregator(publish_and_close, lambda: loop)
    agg.handle_report({"area_id": 0, "direction": "arm", "arming_mode": "away"})
    agg.handle_report({"area_id": 1, "direction": "disarm"})
    assert published == [ArmingSummary("arm", (0,), "away")]
    assert agg.closed is True
    assert agg.has_pending is False
    assert loop.active_handles == []
