"""Synthetic unit tests for Alpha 12 zone alarm/tamper EventEntities.

No network, panels, private data, or real Home Assistant instance.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.event import EventExtraStoredData
from homeassistant.core import State
from homeassistant.helpers.restore_state import RestoreEntity

from custom_components.hikvision_axpro import event as event_platform
from custom_components.hikvision_axpro import live_stream
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DATA_LIVE, DOMAIN
from custom_components.hikvision_axpro.event import (
    HikLastZoneAlarmEvent,
    HikPanelEvent,
    HikZoneAlarmEvent,
)
from custom_components.hikvision_axpro.live_stream import (
    EVENT_ARM_AND_DISARM,
    EVENT_ZONE_ALARM_TAMPER,
    LiveStream,
)
from custom_components.hikvision_axpro.model import DetectorType, Zone, ZoneConfig


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass(frozen=True)
class _Details:
    zone_id: int | None = None
    area_id: int | None = None
    direction: str | None = None
    arming_mode: str | None = None


def _digest(seed: int) -> bytes:
    return bytes([(seed + i) % 256 for i in range(16)])


def _zone(zone_id: int, name: str = "Synthetic Zone", model: str | None = "0x00001") -> Zone:
    return Zone.from_dict(
        {
            "id": zone_id,
            "name": name,
            "status": "online",
            "detectorType": "passiveInfraredDetector",
            "model": model,
            "version": "V1.0.0",
        }
    )


def _zone_config(zone_id: int, name: str = "Configured Zone") -> ZoneConfig:
    return ZoneConfig.from_dict(
        {
            "id": zone_id,
            "zoneName": name,
            "detectorType": "passiveInfraredDetector",
        }
    )


def _zone_row(zone_id: int, name: str = "Synthetic Zone") -> SimpleNamespace:
    return SimpleNamespace(zone=SimpleNamespace(id=zone_id, name=name))


def _make_coordinator(
    *,
    zones: dict[int, Any] | None = None,
    devices: dict[int, Any] | None = None,
    sub_systems: dict[int, Any] | None = None,
    zone_rows: list[Any] | None = None,
    last_update_success: bool = True,
    device_name: str = "AX Pro",
    mac: str = "00:11:22:33:44:55",
) -> tuple[SimpleNamespace, list[Any]]:
    listeners: list[Any] = []
    zone_map = dict(zones or {})
    if zone_rows is None:
        zone_rows = [_zone_row(zid) for zid in zone_map if type(zid) is int]

    def add_listener(cb: Any) -> Any:
        listeners.append(cb)
        return lambda: listeners.remove(cb) if cb in listeners else None

    coordinator = SimpleNamespace(
        axpro=SimpleNamespace(),
        last_update_success=last_update_success,
        state="armed_away",
        zones=zone_map,
        devices=dict(devices or {}),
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
    last_state: State | None = None,
    last_extra: Any = None,
) -> tuple[list[tuple[str | None, dict[str, Any]]], list[Any]]:
    """Attach an EventEntity without a real HA instance and capture writes and removals."""
    history: list[tuple[str | None, dict[str, Any]]] = []
    removals: list[Any] = []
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
def _patched_live_runtime(clock: _FakeClock, fake_observe: Any):
    async def fake_sleep(seconds: float) -> None:
        clock.advance(seconds)

    with (
        patch.object(live_stream, "monotonic", side_effect=clock),
        patch.object(live_stream, "sleep", side_effect=fake_sleep),
        patch.object(live_stream, "observe_stream", side_effect=fake_observe),
    ):
        yield


def test_live_mode_gating_and_entity_metadata() -> None:
    coordinator, listeners = _make_coordinator(
        zones={0: _zone(0, "Front Door"), 3: _zone(3, "Hall Motion")},
        devices={0: _zone_config(0, "Configured Front Door")},
    )
    registry = Mock()

    # Non-live mode: no entities, no device registry writes, no listeners.
    unload_off: list[Any] = []
    added_off: list[Any] = []
    entry_off = SimpleNamespace(entry_id="entry-off", async_on_unload=unload_off.append)
    hass_off = SimpleNamespace(data={DOMAIN: {"entry-off": {DATA_COORDINATOR: coordinator}}})
    with patch.object(event_platform.dr, "async_get", return_value=registry):
        asyncio.run(event_platform.async_setup_entry(hass_off, entry_off, added_off.extend))
    assert added_off == []
    assert unload_off == []
    assert listeners == []
    registry.async_get_or_create.assert_not_called()

    # Live mode: hub panel event, hub last zone alarm, and per-zone alarm events.
    live = LiveStream(coordinator)
    unload_on: list[Any] = []
    added_on: list[Any] = []
    entry_on = SimpleNamespace(entry_id="entry-live", async_on_unload=unload_on.append)
    hass_on = SimpleNamespace(
        data={DOMAIN: {"entry-live": {DATA_COORDINATOR: coordinator, DATA_LIVE: live}}}
    )
    registry_calls_before_add: list[int] = []

    def add_entities(items: list[Any]) -> None:
        registry_calls_before_add.append(registry.async_get_or_create.call_count)
        added_on.extend(items)

    with patch.object(event_platform.dr, "async_get", return_value=registry):
        asyncio.run(event_platform.async_setup_entry(hass_on, entry_on, add_entities))

    # Full zone devices must be registered BEFORE entities are handed to HA.
    assert registry_calls_before_add == [2]
    assert registry.async_get_or_create.call_count == 2
    by_ident = {
        next(iter(call.kwargs["identifiers"])): call.kwargs
        for call in registry.async_get_or_create.call_args_list
    }
    assert by_ident[(DOMAIN, "entry-live-0")]["name"] == "Configured Front Door"
    assert by_ident[(DOMAIN, "entry-live-0")]["via_device"] == (DOMAIN, coordinator.mac)
    assert by_ident[(DOMAIN, "entry-live-0")]["manufacturer"] == "HikVision"
    assert by_ident[(DOMAIN, "entry-live-0")]["sw_version"] == "V1.0.0"
    assert by_ident[(DOMAIN, "entry-live-3")]["name"] == "Hall Motion"

    by_uid = {entity.unique_id: entity for entity in added_on}
    assert set(by_uid) == {
        "entry-live-panel-event",
        "entry-live-last-zone-alarm",
        "entry-live-arming-summary",
        "entry-live-zone-alarm-event-0",
        "entry-live-zone-alarm-event-3",
    }

    panel = by_uid["entry-live-panel-event"]
    assert isinstance(panel, HikPanelEvent)
    assert panel.entity_id == "event.ax_pro_panel_event"
    assert panel.translation_key == "panel_event"
    assert panel.device_info == {"identifiers": {(DOMAIN, coordinator.mac)}}
    assert panel.event_types == [EVENT_ZONE_ALARM_TAMPER, EVENT_ARM_AND_DISARM]

    hub_last = by_uid["entry-live-last-zone-alarm"]
    assert isinstance(hub_last, HikLastZoneAlarmEvent)
    assert hub_last.entity_id == "event.ax_pro_last_zone_alarm"
    assert hub_last.translation_key == "last_zone_alarm"
    assert hub_last.device_info == {"identifiers": {(DOMAIN, coordinator.mac)}}
    assert hub_last.event_types == [EVENT_ZONE_ALARM_TAMPER]
    assert hub_last.has_entity_name is True
    assert hub_last.should_poll is False
    assert hub_last.entity_registry_enabled_default is True

    zone0 = by_uid["entry-live-zone-alarm-event-0"]
    assert isinstance(zone0, HikZoneAlarmEvent)
    assert zone0.entity_id == "event.ax_pro_zone_alarm_event_0"
    assert zone0.translation_key == "zone_alarm_event"
    assert zone0.device_info == {"identifiers": {(DOMAIN, "entry-live-0")}}
    assert zone0.event_types == [EVENT_ZONE_ALARM_TAMPER]
    assert zone0.has_entity_name is True
    assert zone0.should_poll is False
    assert zone0.entity_registry_enabled_default is True

    zone3 = by_uid["entry-live-zone-alarm-event-3"]
    assert isinstance(zone3, HikZoneAlarmEvent)
    assert zone3.entity_id == "event.ax_pro_zone_alarm_event_3"
    assert zone3.device_info == {"identifiers": {(DOMAIN, "entry-live-3")}}

    coordinator.async_request_refresh.assert_not_called()
    for cb in unload_on:
        cb()
    assert listeners == []


def test_zone_id_zero_and_strict_int_validation() -> None:
    clock = _FakeClock()
    coordinator, _ = _make_coordinator(
        zones={0: _zone(0, "Secret Zone Zero"), 1: _zone(1, "Secret Zone One")},
        sub_systems={0: SimpleNamespace(id=0), 1: SimpleNamespace(id=1)},
    )
    stream = LiveStream(coordinator)
    panel = HikPanelEvent(coordinator, "entry-1", stream)
    hub_last = HikLastZoneAlarmEvent(coordinator, "entry-1", stream)
    zone0 = HikZoneAlarmEvent(coordinator, _zone(0), "entry-1", stream)
    zone1 = HikZoneAlarmEvent(coordinator, _zone(1), "entry-1", stream)

    # Reject bool and negative IDs at construction time.
    for bad_id in (False, True, -1, "0", None):
        with pytest.raises(ValueError):
            HikZoneAlarmEvent(coordinator, SimpleNamespace(id=bad_id), "entry-1", stream)  # type: ignore[arg-type]

    panel_hist, panel_rem = _attach_entity(panel)
    hub_hist, hub_rem = _attach_entity(hub_last)
    z0_hist, z0_rem = _attach_entity(zone0)
    z1_hist, z1_rem = _attach_entity(zone1)

    async def fake_observe(client, counts, *, extended, on_open, on_live):
        on_open()
        # ID 0 with area 0 + duplicate within dedup window.
        on_live("cid_zone_alarm_tamper", _digest(1), _Details(zone_id=0, area_id=0))
        on_live("cid_zone_alarm_tamper", _digest(1), _Details(zone_id=0, area_id=0))
        # ID 1 with area 1.
        on_live("cid_zone_alarm_tamper", _digest(2), _Details(zone_id=1, area_id=1))
        return "auth_required"

    with _patched_live_runtime(clock, fake_observe):
        asyncio.run(stream.run())

    assert [a for _, a in panel_hist] == [
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "area_id": 0, "zone_id": 0},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 2, "area_id": 1, "zone_id": 1},
    ]
    assert [a for _, a in hub_hist] == [
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "area_id": 0, "zone_id": 0},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 2, "area_id": 1, "zone_id": 1},
    ]
    assert [a for _, a in z0_hist] == [
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "zone_id": 0, "area_id": 0},
    ]
    assert [a for _, a in z1_hist] == [
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "zone_id": 1, "area_id": 1},
    ]

    # Direct _receive defense-in-depth: reject bools, strings, negatives, and extra metadata.
    for payload in (
        {"zone_id": False, "area_id": True, "name": "Secret", "direction": "arm"},
        {"zone_id": True, "area_id": -1, "arming_mode": "away"},
        {"zone_id": "0", "area_id": "1"},
        {"zone_id": -1},
        {"zone_id": 0.0},
        None,
    ):
        zone0._receive(EVENT_ZONE_ALARM_TAMPER, payload)  # type: ignore[arg-type]
        zone1._receive(EVENT_ZONE_ALARM_TAMPER, payload)  # type: ignore[arg-type]

    assert len(z0_hist) == 1
    assert len(z1_hist) == 1

    # Hub still emits with stripped invalid fields and own sequence.
    hub_last._receive(
        EVENT_ZONE_ALARM_TAMPER,
        {
            "sequence": 999,
            "zone_id": False,  # type: ignore[dict-item]
            "area_id": True,  # type: ignore[dict-item]
            "name": "Secret Zone Zero",
            "direction": "arm",
            "arming_mode": "away",
        },
    )
    assert hub_hist[-1][1] == {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 3}

    # Zone 0 strips foreign metadata and protects sequence.
    zone0._receive(
        EVENT_ZONE_ALARM_TAMPER,
        {
            "sequence": 999,
            "zone_id": 0,
            "area_id": True,  # type: ignore[dict-item]
            "name": "Secret Zone Zero",
            "direction": "disarm",
        },
    )
    assert z0_hist[-1][1] == {
        "event_type": EVENT_ZONE_ALARM_TAMPER,
        "sequence": 2,
        "zone_id": 0,
    }
    assert "Secret" not in str(hub_hist) + str(z0_hist) + str(z1_hist)

    for rem in (*panel_rem, *hub_rem, *z0_rem, *z1_rem):
        rem()


def test_unresolved_zone_emits_on_hub_only_with_fresh_attributes() -> None:
    clock = _FakeClock()
    coordinator, _ = _make_coordinator(
        zones={0: _zone(0, "Entry Door"), 2: _zone(2, "Ambiguous Zone")},
        sub_systems={1: SimpleNamespace(id=1)},
        zone_rows=[_zone_row(0), _zone_row(2), _zone_row(2)],  # Zone 2 is ambiguous.
    )
    stream = LiveStream(coordinator)
    hub_last = HikLastZoneAlarmEvent(coordinator, "entry-1", stream)
    zone0 = HikZoneAlarmEvent(coordinator, _zone(0), "entry-1", stream)
    zone2 = HikZoneAlarmEvent(coordinator, _zone(2), "entry-1", stream)

    hub_hist, hub_rem = _attach_entity(hub_last)
    z0_hist, z0_rem = _attach_entity(zone0)
    z2_hist, z2_rem = _attach_entity(zone2)

    async def fake_observe(client, counts, *, extended, on_open, on_live):
        on_open()
        # 1. Resolved zone 0 with area 1.
        on_live("cid_zone_alarm_tamper", _digest(1), _Details(zone_id=0, area_id=1))
        # 2. Unknown zone 99 with known area 1 -> hub emits with area_id only.
        on_live("cid_zone_alarm_tamper", _digest(2), _Details(zone_id=99, area_id=1))
        # 3. Unknown zone and unknown area -> hub emits with sequence only (no stale area/zone).
        on_live("cid_zone_alarm_tamper", _digest(3), _Details(zone_id=99, area_id=99))
        # 4. Ambiguous zone 2 -> LiveStream leaves zone unresolved -> hub emits, zone2 ignores.
        on_live("cid_zone_alarm_tamper", _digest(4), _Details(zone_id=2, area_id=1))
        # 5. Inventory not ready -> LiveStream leaves zone unresolved -> hub emits, zone0 ignores.
        coordinator.last_update_success = False
        on_live("cid_zone_alarm_tamper", _digest(5), _Details(zone_id=0, area_id=1))
        # 6. Inventory ready again; zone 0 without area -> clears prior area_id on zone0.
        coordinator.last_update_success = True
        on_live("cid_zone_alarm_tamper", _digest(6), _Details(zone_id=0))
        return "auth_required"

    with _patched_live_runtime(clock, fake_observe):
        asyncio.run(stream.run())

    assert [a for _, a in hub_hist] == [
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "area_id": 1, "zone_id": 0},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 2, "area_id": 1},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 3},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 4, "area_id": 1},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 5},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 6, "zone_id": 0},
    ]
    assert [a for _, a in z0_hist] == [
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "zone_id": 0, "area_id": 1},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 2, "zone_id": 0},
    ]
    assert z2_hist == []
    assert zone2.state is None

    for rem in (*hub_rem, *z0_rem, *z2_rem):
        rem()


def test_arm_disarm_isolation_and_reconnect_preservation() -> None:
    clock = _FakeClock()
    coordinator, _ = _make_coordinator(
        zones={0: _zone(0)},
        sub_systems={1: SimpleNamespace(id=1)},
    )
    stream = LiveStream(coordinator)
    panel = HikPanelEvent(coordinator, "entry-1", stream)
    hub_last = HikLastZoneAlarmEvent(coordinator, "entry-1", stream)
    zone0 = HikZoneAlarmEvent(coordinator, _zone(0), "entry-1", stream)

    panel_hist, panel_rem = _attach_entity(panel)
    hub_hist, hub_rem = _attach_entity(hub_last)
    z0_hist, z0_rem = _attach_entity(zone0)

    attempt = 0

    async def fake_observe(client, counts, *, extended, on_open, on_live):
        nonlocal attempt
        attempt += 1
        on_open()
        if attempt == 1:
            on_live(
                "cid_arm_and_disarm",
                _digest(1),
                _Details(area_id=1, direction="arm", arming_mode="away"),
            )
            on_live("cid_zone_alarm_tamper", _digest(2), _Details(zone_id=0, area_id=1))
            on_live(
                "cid_arm_and_disarm",
                _digest(3),
                _Details(area_id=1, direction="disarm"),
            )
            clock.advance(live_stream.HEALTHY_MIN_SECONDS + 1)
            return "complete"
        if attempt == 2:
            # Second connection after healthy reconnect: sequences must continue, never reset.
            on_live("cid_zone_alarm_tamper", _digest(4), _Details(zone_id=0))
            return "connection_error"
        return "auth_required"

    with _patched_live_runtime(clock, fake_observe):
        asyncio.run(stream.run())

    # Unknown category ignored directly as well.
    hub_last._receive("other_event", {"zone_id": 0, "area_id": 1})
    zone0._receive("other_event", {"zone_id": 0, "area_id": 1})

    assert [a["sequence"] for _, a in panel_hist] == [1, 2, 3, 4]
    assert [a["event_type"] for _, a in panel_hist] == [
        EVENT_ARM_AND_DISARM,
        EVENT_ZONE_ALARM_TAMPER,
        EVENT_ARM_AND_DISARM,
        EVENT_ZONE_ALARM_TAMPER,
    ]
    assert [a for _, a in hub_hist] == [
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "area_id": 1, "zone_id": 0},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 2, "zone_id": 0},
    ]
    assert [a for _, a in z0_hist] == [
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "zone_id": 0, "area_id": 1},
        {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 2, "zone_id": 0},
    ]
    assert stream.snapshot()["reconnects"] == 2
    assert coordinator.state == "armed_away"
    coordinator.async_request_refresh.assert_not_called()

    for rem in (*panel_rem, *hub_rem, *z0_rem):
        rem()


def test_entry_isolation_across_overlapping_zones_and_areas() -> None:
    coord_a, listeners_a = _make_coordinator(
        zones={0: _zone(0, "Panel A Door")},
        sub_systems={1: SimpleNamespace(id=1)},
        device_name="Panel A",
        mac="00:11:22:33:44:aa",
    )
    coord_b, listeners_b = _make_coordinator(
        zones={0: _zone(0, "Panel B Door")},
        sub_systems={1: SimpleNamespace(id=1)},
        device_name="Panel B",
        mac="00:11:22:33:44:bb",
    )
    live_a = LiveStream(coord_a)
    live_b = LiveStream(coord_b)
    unload_a: list[Any] = []
    unload_b: list[Any] = []
    added_a: list[Any] = []
    added_b: list[Any] = []
    entry_a = SimpleNamespace(entry_id="entry-a", async_on_unload=unload_a.append)
    entry_b = SimpleNamespace(entry_id="entry-b", async_on_unload=unload_b.append)
    hass = SimpleNamespace(
        data={
            DOMAIN: {
                "entry-a": {DATA_COORDINATOR: coord_a, DATA_LIVE: live_a},
                "entry-b": {DATA_COORDINATOR: coord_b, DATA_LIVE: live_b},
            }
        }
    )

    with patch.object(event_platform.dr, "async_get", return_value=Mock()):
        asyncio.run(event_platform.async_setup_entry(hass, entry_a, added_a.extend))
        asyncio.run(event_platform.async_setup_entry(hass, entry_b, added_b.extend))

    attached_a = {e.unique_id: _attach_entity(e) for e in added_a}
    attached_b = {e.unique_id: _attach_entity(e) for e in added_b}

    live_a._notify_event_listeners(EVENT_ZONE_ALARM_TAMPER, {"zone_id": 0, "area_id": 1})
    assert len(attached_a["entry-a-panel-event"][0]) == 1
    assert len(attached_a["entry-a-last-zone-alarm"][0]) == 1
    assert len(attached_a["entry-a-zone-alarm-event-0"][0]) == 1
    assert all(len(hist) == 0 for hist, _ in attached_b.values())

    live_b._notify_event_listeners(EVENT_ZONE_ALARM_TAMPER, {"zone_id": 0})
    assert len(attached_b["entry-b-last-zone-alarm"][0]) == 1
    assert len(attached_b["entry-b-zone-alarm-event-0"][0]) == 1
    assert len(attached_a["entry-a-zone-alarm-event-0"][0]) == 1

    # Unloading entry A leaves entry B discovery and live listeners intact.
    for cb in unload_a:
        cb()
    for _, rems in attached_a.values():
        for rem in rems:
            rem()
    assert listeners_a == []
    assert len(listeners_b) == 1

    coord_b.zones[4] = _zone(4, "Panel B Late Zone")
    for cb in list(listeners_b):
        cb()
    assert any(e.unique_id == "entry-b-zone-alarm-event-4" for e in added_b)

    for cb in unload_b:
        cb()
    for _, rems in attached_b.values():
        for rem in rems:
            rem()
    assert listeners_b == []


def test_late_zone_discovery_deduplication_and_unload_cleanup() -> None:
    coordinator, listeners = _make_coordinator(
        zones={0: _zone(0, "Initial Zone")},
        devices={0: _zone_config(0, "Configured Initial Zone")},
        last_update_success=False,
    )
    live = LiveStream(coordinator)
    registry = Mock()
    unloads: list[Any] = []
    added: dict[str, Any] = {}
    add_batches: list[list[str]] = []

    def add_entities(items: list[Any]) -> None:
        batch_uids: list[str] = []
        for item in items:
            assert item.unique_id not in added, f"duplicate entity {item.unique_id}"
            added[item.unique_id] = item
            batch_uids.append(item.unique_id)
        add_batches.append(batch_uids)

    entry = SimpleNamespace(entry_id="entry-disc", async_on_unload=unloads.append)
    hass = SimpleNamespace(
        data={DOMAIN: {"entry-disc": {DATA_COORDINATOR: coordinator, DATA_LIVE: live}}}
    )

    with patch.object(event_platform.dr, "async_get", return_value=registry):
        asyncio.run(event_platform.async_setup_entry(hass, entry, add_entities))

        # Initial setup with last_update_success=False adds hub entities only.
        assert set(added) == {
            "entry-disc-panel-event",
            "entry-disc-last-zone-alarm",
            "entry-disc-arming-summary",
        }
        registry.async_get_or_create.assert_not_called()

        # Failed update must not discover zone 0.
        for cb in list(listeners):
            cb()
        assert "entry-disc-zone-alarm-event-0" not in added
        registry.async_get_or_create.assert_not_called()

        # First successful update discovers zone 0 and registers full device metadata.
        coordinator.last_update_success = True
        for cb in list(listeners):
            cb()
        assert "entry-disc-zone-alarm-event-0" in added
        writes_after_z0 = registry.async_get_or_create.call_count
        assert writes_after_z0 == 1
        assert registry.async_get_or_create.call_args.kwargs["name"] == "Configured Initial Zone"

        # Repeated successful updates must not duplicate entities or rewrite device registry.
        batches_before = len(add_batches)
        for cb in list(listeners):
            cb()
        assert len(add_batches) == batches_before
        assert registry.async_get_or_create.call_count == writes_after_z0

        # Late zone 5 added during a failed update is ignored until update succeeds.
        coordinator.zones[5] = _zone(5, "Late Zone")
        coordinator.zone_status.zone_list.append(_zone_row(5, "Late Zone"))
        coordinator.last_update_success = False
        for cb in list(listeners):
            cb()
        assert "entry-disc-zone-alarm-event-5" not in added

        # Invalid zone IDs are never turned into per-zone event entities.
        coordinator.zones[-2] = SimpleNamespace(
            id=-2, name="Bad Negative", model=None, detector_type=DetectorType.OTHER, version=None
        )
        coordinator.last_update_success = True
        for cb in list(listeners):
            cb()
        assert "entry-disc-zone-alarm-event-5" in added
        assert "entry-disc-zone-alarm-event--2" not in added

        # Removing and re-adding zone 5 must never create a duplicate entity.
        del coordinator.zones[5]
        for cb in list(listeners):
            cb()
        coordinator.zones[5] = _zone(5, "Late Zone Returned")
        for cb in list(listeners):
            cb()
        assert list(added).count("entry-disc-zone-alarm-event-5") == 1

        # Newly discovered zone 5 entity receives zone 5 alarms without affecting zone 0.
        z0_hist, z0_rem = _attach_entity(added["entry-disc-zone-alarm-event-0"])
        z5_hist, z5_rem = _attach_entity(added["entry-disc-zone-alarm-event-5"])
        live._notify_event_listeners(EVENT_ZONE_ALARM_TAMPER, {"zone_id": 5})
        assert z0_hist == []
        assert [a for _, a in z5_hist] == [
            {"event_type": EVENT_ZONE_ALARM_TAMPER, "sequence": 1, "zone_id": 5}
        ]

        # Removal unsubscribes from LiveStream; unload unsubscribes from coordinator.
        assert len(live._event_listeners) == 2
        for rem in (*z0_rem, *z5_rem):
            rem()
        assert live._event_listeners == set()
        live._notify_event_listeners(EVENT_ZONE_ALARM_TAMPER, {"zone_id": 5})
        assert len(z5_hist) == 1

        for cb in unloads:
            cb()
        assert listeners == []
        coordinator.zones[9] = _zone(9, "Post-Unload Zone")
        # No listeners remain to discover zone 9.
        assert "entry-disc-zone-alarm-event-9" not in added
        coordinator.async_request_refresh.assert_not_called()


def test_standard_event_entity_restore_semantics() -> None:
    coordinator, _ = _make_coordinator(zones={0: _zone(0)})
    stream = LiveStream(coordinator)
    hub_last = HikLastZoneAlarmEvent(coordinator, "entry-restore", stream)
    zone0 = HikZoneAlarmEvent(coordinator, _zone(0), "entry-restore", stream)

    restored_ts = "2026-01-02T03:04:05.678+00:00"
    restored_hub_extra = EventExtraStoredData(
        EVENT_ZONE_ALARM_TAMPER, {"sequence": 4, "zone_id": 0, "area_id": 1}
    )
    restored_zone_extra = EventExtraStoredData(
        EVENT_ZONE_ALARM_TAMPER, {"sequence": 2, "zone_id": 0, "area_id": 1}
    )

    hub_hist, hub_rem = _attach_entity(
        hub_last,
        last_state=State(hub_last.entity_id, restored_ts),
        last_extra=restored_hub_extra,
    )
    z0_hist, z0_rem = _attach_entity(
        zone0,
        last_state=State(zone0.entity_id, restored_ts),
        last_extra=restored_zone_extra,
    )

    # Restored state is preserved untouched on startup before any new live event arrives.
    assert hub_hist == []
    assert z0_hist == []
    assert hub_last.state == restored_ts
    assert hub_last.state_attributes == {
        "event_type": EVENT_ZONE_ALARM_TAMPER,
        "sequence": 4,
        "zone_id": 0,
        "area_id": 1,
    }
    assert zone0.state == restored_ts
    assert zone0.state_attributes == {
        "event_type": EVENT_ZONE_ALARM_TAMPER,
        "sequence": 2,
        "zone_id": 0,
        "area_id": 1,
    }

    # A new live event replaces restored attributes cleanly with fresh ones.
    stream._notify_event_listeners(EVENT_ZONE_ALARM_TAMPER, {"zone_id": 0})
    assert len(hub_hist) == 1
    assert hub_hist[0][1] == {
        "event_type": EVENT_ZONE_ALARM_TAMPER,
        "sequence": 1,
        "zone_id": 0,
    }
    assert len(z0_hist) == 1
    assert z0_hist[0][1] == {
        "event_type": EVENT_ZONE_ALARM_TAMPER,
        "sequence": 1,
        "zone_id": 0,
    }

    for rem in (*hub_rem, *z0_rem):
        rem()
    assert stream._event_listeners == set()
