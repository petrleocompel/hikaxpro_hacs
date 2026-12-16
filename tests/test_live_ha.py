"""Real HA event entities and synthetic HTTP messages. No sockets or panel commands."""

import asyncio
from datetime import timedelta
import json
import logging
from pathlib import Path
import re
from unittest.mock import patch

import pytest
import yaml
from homeassistant import loader
from homeassistant.components.automation.config import PLATFORM_SCHEMA
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import restore_state
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.template import Template

from custom_components import hikvision_axpro as integration
from custom_components.hikvision_axpro import (
    alarm_control_panel, button, config_flow, diagnostics, event, sensor, stream_probe,
)
from custom_components.hikvision_axpro.const import (
    DATA_COORDINATOR, DATA_LIVE, DATA_LIVE_TASK, DATA_STREAM, DOMAIN, ENABLE_LIVE_EVENTS,
)
from tools.check_v4_registry import _load

from .test_ha_lifecycle import Panel, _entry
from .test_stream_probe import _FakeRequestCM, _FakeResponse, _multipart_msg


def test_live_option_defaults_off_for_existing_and_new_entries():
    params = {"host": "test.invalid", "username": "test", "password": "test"}
    assert config_flow.STEP_USER_DATA_SCHEMA(params)[ENABLE_LIVE_EVENTS] is False
    assert config_flow._options_schema(params)({})[ENABLE_LIVE_EVENTS] is False
    enabled = config_flow._options_schema({**params, ENABLE_LIVE_EVENTS: True})
    assert enabled({})[ENABLE_LIVE_EVENTS] is True
    assert enabled({ENABLE_LIVE_EVENTS: False})[ENABLE_LIVE_EVENTS] is False


@pytest.mark.parametrize(
    ("example_alias", "attrs", "expected_text"),
    [
        ("AX Pro zone report", {"event_type": "zone_alarm_tamper", "zone_id": 0, "area_id": 1},
         "zone 0, area 1."),
        ("AX Pro area summary", {"event_type": "arm", "area_ids": [0, 3], "area_count": 2},
         "Arming reported for 2 areas (0, 3)."),
        ("AX Pro area summary", {"event_type": "disarm", "area_ids": [1], "area_count": 1},
         "Disarming reported for 1 area (1)."),
    ],
)
def test_live_notification_example(tmp_path, example_alias, attrs, expected_text):
    """Validate the actual example and render its templates without sending anything."""
    guide = Path(__file__).resolve().parents[1] / "docs" / "LIVE_EVENTS.md"
    blocks = re.findall(
        r"^```yaml\n(.*?)^```$", guide.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL
    )
    examples = [yaml.safe_load(block) for block in blocks]
    matches = [item for item in examples if item.get("alias") == example_alias]
    assert len(matches) == 1, f"Expected one automation named {example_alias}"
    example = matches[0]

    async def exercise():
        hass = HomeAssistant(str(tmp_path))
        loader.async_setup(hass)
        try:
            PLATFORM_SCHEMA(example)
            entity_id = example["triggers"][0]["entity_id"]
            condition = Template(example["conditions"][0]["value_template"], hass)
            message = Template(example["actions"][0]["data"]["message"], hass)
            stamp = "2026-01-01T10:00:00.001+00:00"
            first = State(entity_id, stamp, {**attrs, "sequence": 1})
            unknown = State(entity_id, "unknown")
            unavailable = State(entity_id, "unavailable")
            renamed = State(entity_id, stamp, {**first.attributes, "friendly_name": "A new label"})
            same_ms = State(entity_id, stamp, {**attrs, "sequence": 2})
            for before, after, expected in (
                (None, first, False), (unavailable, first, False),
                (first, None, False), (first, unavailable, False),
                (first, unknown, False), (first, renamed, False),
                (unknown, first, True), (first, same_ms, True),
            ):
                variables = {"trigger": {"from_state": before, "to_state": after}}
                assert condition.async_render(variables) is expected
                if expected:
                    assert expected_text in message.async_render(variables)
        finally:
            await hass.async_stop(force=True)

    asyncio.run(exercise())


def test_live_event_lifecycle(tmp_path, caplog):
    asyncio.run(_exercise(tmp_path))
    assert "secret-payload" not in caplog.text


async def _exercise(folder):
    hass, _, registry = await _load(folder)
    await restore_state.async_load(hass)
    panels = [Panel(1), Panel(2)]
    entries = [_entry(panel, i) for i, panel in enumerate(panels, 1)]
    first, second = entries
    clients = {panel.host: panel for panel in panels}
    platforms = {}
    received = asyncio.Event()
    proceed = asyncio.Event()

    async def forward(entry, domains):
        assert "event" in domains
        platforms[entry.entry_id] = []
        # Register the parent device before the zones reference it via via_device.
        for domain, module in (
            ("alarm_control_panel", alarm_control_panel),
            ("sensor", sensor), ("button", button), ("event", event),
        ):
            platform = EntityPlatform(
                hass=hass, logger=logging.getLogger(__name__), domain=domain,
                platform_name=DOMAIN, platform=module, scan_interval=timedelta(seconds=30),
                entity_namespace=None,
            )
            platforms[entry.entry_id].append(platform)
            assert await platform.async_setup_entry(entry)

    async def unload(entry, _domains):
        for platform in platforms.pop(entry.entry_id):
            await platform.async_reset()
        return True

    def state(entry, domain, suffix):
        entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}-{suffix}")
        return hass.states.get(entity_id) if entity_id else None

    async def hold():
        received.set()
        await proceed.wait()

    def active(kind, zone, **extra):
        return _multipart_msg(json.dumps({
            "eventType": "cidEvent", "eventState": "active",
            "CIDEvent": {"type": kind, "zone": zone, "name": "secret-payload", **extra},
        }).encode())

    # Deliberately overlapping area numbers and different zone inventories.
    # An event on the first entry must never resolve using the peer's zones.
    panels[0].zones = [{"Zone": {"id": 0, "name": "Synthetic", "status": "online"}}]
    panels[1].zones = [{"Zone": {"id": 1, "name": "Peer", "status": "online"}}]
    for panel in panels:
        panel.areas = [{"SubSys": {"id": 1, "alarm": False, "arming": "away"}}]

    # Sample the actual HA state between reads. No callback or parser mocks.
    history = []

    def next_chunk(payload):
        def read():
            history.append(dict(state(first, "event", "panel-event").attributes))
            return payload
        return read

    alarm = active("zoneAlarmTamper", 0, system=1, code=1103)
    body = (
        _multipart_msg(b'{"eventType":"cidEvent","eventState":"inactive"}')
        + active("armAndDisarm", 0, system=1, code=3401)
    )
    xml = (
        b"<EventNotificationAlert><eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<cidEvent><type>armAndDisarm</type><code>1401</code><system>1</system></cidEvent>"
        b"</EventNotificationAlert>"
    )
    response = _FakeResponse(chunks=[
        body[:32], body[32:], next_chunk(alarm * 2),
        next_chunk(_multipart_msg(xml, ctype="application/xml")),
        next_chunk(active("armAndDisarm", 0, code=3401, standardCIDcode=1401)),
        next_chunk(active("zoneAlarmTamper", 1, system=77)), hold,
    ])
    panels[0]._cookie = "WebSession=secret-payload"
    panels[0].user_level = 1
    try:
        for entry in entries:
            hass.config_entries._entries[entry.entry_id] = entry
        hass.config_entries.async_update_entry(first, data={**first.data, ENABLE_LIVE_EVENTS: True})
        with (
            patch.object(integration.hikaxpro, "HikAxPro", side_effect=lambda host, *a, **k: clients[host]),
            patch.object(hass.config_entries, "async_forward_entry_setups", side_effect=forward),
            patch.object(hass.config_entries, "async_unload_platforms", side_effect=unload),
            patch.object(stream_probe.aiohttp.ClientSession, "get", return_value=_FakeRequestCM(response)) as get,
        ):
            assert await integration.async_setup_entry(hass, second)
            get.assert_not_called()
            assert state(second, "sensor", "stream-probe-status").state == "idle"
            assert state(second, "event", "panel-event") is None
            assert state(second, "event", "arming-summary") is None
            assert state(second, "event", "last-zone-alarm") is None
            assert state(second, "event", "zone-alarm-event-1") is None
            assert await integration.async_setup_entry(hass, first)
            data = hass.data[DOMAIN][first.entry_id]
            assert DATA_STREAM not in data
            assert DATA_LIVE not in hass.data[DOMAIN][second.entry_id]
            coordinator = data[DATA_COORDINATOR]
            before = coordinator.state
            await asyncio.wait_for(received.wait(), 3)
            get.assert_called_once()
            assert panels[0].calls == panels[1].calls
            assert coordinator.state == before
            current = state(first, "event", "panel-event")
            assert current.attributes["event_type"] == "zone_alarm_tamper"
            assert current.attributes["sequence"] == 5
            details = {"zone_id", "area_id", "direction", "arming_mode"}
            history.append(dict(current.attributes))
            assert [a["sequence"] for a in history] == [1, 2, 3, 4, 5]
            assert [a["event_type"] for a in history] == [
                "arm_and_disarm", "zone_alarm_tamper", "arm_and_disarm",
                "arm_and_disarm", "zone_alarm_tamper",
            ]
            assert [{k: a[k] for k in details & a.keys()} for a in history] == [
                {"area_id": 1, "direction": "arm", "arming_mode": "away"},
                {"area_id": 1, "zone_id": 0},
                {"area_id": 1, "direction": "disarm"},
                {}, {},
            ]
            # An unresolved event updates the hub only. It cannot inherit
            # old IDs or overwrite the last matched alarm on the zone.
            latest = state(first, "event", "last-zone-alarm")
            assert latest.attributes["sequence"] == 2
            assert latest.attributes["event_type"] == "zone_alarm_tamper"
            assert details.isdisjoint(latest.attributes)
            matched = state(first, "event", "zone-alarm-event-0")
            assert matched.attributes["sequence"] == 1
            assert matched.attributes["zone_id"] == 0
            assert matched.attributes["area_id"] == 1
            assert state(first, "event", "zone-alarm-event-1") is None
            assert "secret-payload" not in str(history) + str(matched) + str(latest)
            assert all("code" not in item and "system" not in item for item in history)
            status = state(first, "sensor", "live-stream-status")
            assert status.state == "listening"
            assert status.attributes["events"] == 5
            assert status.attributes["duplicates"] == 1
            assert registry.async_get(current.entity_id).device_id == registry.async_get(status.entity_id).device_id
            report = await diagnostics.async_get_config_entry_diagnostics(hass, first)
            assert report["live_stream"]["last_event"] == "zone_alarm_tamper"
            assert report["live_stream"]["detail_counts"] == {
                "zone_matched": 1, "zone_unresolved": 1, "arm": 1,
                "disarm": 1, "direction_unknown": 1,
            }
            assert not (set(report["live_stream"]) & details)
            assert "event_stream" not in report
            assert "secret-payload" not in json.dumps(report) + str(current) + str(status)
            assert "live_stream" not in await diagnostics.async_get_config_entry_diagnostics(hass, second)
            assert await integration.async_unload_entry(hass, first)
            await first._async_process_on_unload(hass)
            assert data[DATA_LIVE_TASK].done() and response.closed
            hass.config_entries.async_update_entry(first, data={**first.data, ENABLE_LIVE_EVENTS: False})
            assert await integration.async_setup_entry(hass, first)
            assert DATA_LIVE not in hass.data[DOMAIN][first.entry_id]
            assert state(first, "sensor", "stream-probe-status").state == "idle"
            get.assert_called_once()
            for entry in entries:
                assert await integration.async_unload_entry(hass, entry)
                await entry._async_process_on_unload(hass)
    finally:
        proceed.set()
        await hass.async_stop(force=True)


def test_platform_setup_failure_never_starts_listener(tmp_path):
    async def fail_setup():
        hass, _, _ = await _load(tmp_path)
        panel = Panel(1)
        entry = _entry(panel, 1)
        hass.config_entries._entries[entry.entry_id] = entry
        hass.config_entries.async_update_entry(entry, data={**entry.data, ENABLE_LIVE_EVENTS: True})
        try:
            with (
                patch.object(integration.hikaxpro, "HikAxPro", return_value=panel),
                patch.object(hass.config_entries, "async_forward_entry_setups", side_effect=RuntimeError),
                patch.object(stream_probe.aiohttp.ClientSession, "get") as get,
                pytest.raises(RuntimeError),
            ):
                await integration.async_setup_entry(hass, entry)
            get.assert_not_called()
            assert entry.entry_id not in hass.data[DOMAIN]
        finally:
            await hass.async_stop(force=True)

    asyncio.run(fail_setup())


def test_synthetic_five_minute_delivery_reopens_with_current_session():
    """Model the observed traffic volume. The body equality here is synthetic."""
    from types import SimpleNamespace
    from custom_components.hikvision_axpro import live_stream

    panel = Panel(1)
    panel._cookie = "WebSession=first"
    panel.user_level = 1
    live = live_stream.LiveStream(SimpleNamespace(last_update_success=True, axpro=panel))
    messages = []
    live.listen_event(lambda kind, details: messages.append(kind))
    clock = [0.0]
    inactive = _multipart_msg(b'{"eventType":"cidEvent","eventState":"inactive"}')
    arm = _multipart_msg(b'{"eventType":"cidEvent","eventState":"active","CIDEvent":{"type":"armAndDisarm"}}')
    alarm = _multipart_msg(b'{"eventType":"cidEvent","eventState":"active","CIDEvent":{"type":"zoneAlarmTamper","code":1103}}')

    def at(offset, chunk):
        def read():
            clock[0] = offset
            return chunk
        return read

    first = _FakeResponse(chunks=[
        *[inactive] * 116, at(260.501, arm * 4), at(267.349, alarm),
        at(267.350, alarm), at(274.526, arm * 4), *[inactive] * 17,
        at(300.537, b""),
    ])
    second = _FakeResponse(chunks=[alarm, b"--MIME_boundary--\r\n"])
    rejected = _FakeResponse(status=401)
    delays = []

    async def delay(seconds):
        assert first.closed
        delays.append(seconds)
        clock[0] += seconds
        panel._cookie = "WebSession=second"
        assert len(delays) <= 2

    with (
        patch.object(live_stream, "monotonic", side_effect=lambda: clock[0]),
        patch.object(live_stream, "sleep", side_effect=delay),
        patch.object(stream_probe.aiohttp.ClientSession, "get", side_effect=[
            _FakeRequestCM(x) for x in (first, second, rejected)
        ]) as get,
    ):
        asyncio.run(live.run())

    assert get.call_count == 3 and second.closed and rejected.closed
    assert get.call_args_list[0].kwargs["headers"]["Cookie"] == "WebSession=first"
    assert get.call_args_list[1].kwargs["headers"]["Cookie"] == "WebSession=second"
    assert messages == ["arm_and_disarm", "zone_alarm_tamper"] * 2
    assert delays == [2, 15]
    stats = live.snapshot()
    assert stats["status"] == "auth_required"
    assert stats["connections"] == 2 and stats["reconnects"] == 1
    assert stats["duplicates"] == 7 and stats["events"] == 4
    assert not panel.calls and "WebSession" not in json.dumps(stats)


def test_valid_headers_followed_by_empty_connection_retry_with_backoff():
    """An EOF before the first part can be transient even with valid headers."""
    from types import SimpleNamespace
    from custom_components.hikvision_axpro import live_stream

    panel = Panel(1)
    panel._cookie = "WebSession=synthetic"
    panel.user_level = 1
    live = live_stream.LiveStream(SimpleNamespace(last_update_success=True, axpro=panel))
    responses = [_FakeResponse(chunks=[]), _FakeResponse(status=401)]
    with (
        patch.object(live_stream, "sleep", side_effect=[None]) as delay,
        patch.object(stream_probe.aiohttp.ClientSession, "get", side_effect=[
            _FakeRequestCM(x) for x in responses
        ]) as get,
    ):
        asyncio.run(live.run())
    delay.assert_awaited_once_with(15)
    assert get.call_count == 2 and all(r.closed for r in responses)
    assert live.status == "auth_required" and live.snapshot()["events"] == 0


def test_stale_delivery_cannot_affect_next_connection():
    """An old callback must not report a fresh connection or event after retry."""
    from types import SimpleNamespace
    from custom_components.hikvision_axpro import live_stream

    live = live_stream.LiveStream(SimpleNamespace(last_update_success=True, axpro=Panel(1)))
    old = []

    async def transport(client, counts, *, extended, on_open, on_live):
        if not old:
            on_open()
            old.extend([on_open, on_live])
            return "connection_error"
        old[0]()
        old[1]("cid_zone_alarm_tamper", bytes(16))
        return "auth_required"

    with (
        patch.object(live_stream, "sleep", side_effect=[None]),
        patch.object(live_stream, "observe_stream", side_effect=transport),
    ):
        asyncio.run(live.run())
    assert live.snapshot()["events"] == 0
    assert live.snapshot()["connections"] == 1


def test_short_alarm_between_two_polled_snapshots(tmp_path):
    """The event must survive all 17 subsequent area disarm reports."""
    asyncio.run(_short_alarm(tmp_path))


async def _short_alarm(folder):
    hass, devices, registry = await _load(folder)
    await restore_state.async_load(hass)
    panel = Panel(1)
    panel._cookie = "WebSession=synthetic"
    panel.user_level = 1
    panel.zones = [
        {"Zone": {"id": zone, "name": f"Detector {zone + 1}", "status": "online"}}
        for zone in (0, 5)
    ]
    areas = range(1, 18)
    panel.areas = [
        {"SubSys": {"id": area, "alarm": False, "arming": "disarm"}}
        for area in areas
    ]
    entry = _entry(panel, 1)
    hass.config_entries._entries[entry.entry_id] = entry
    hass.config_entries.async_update_entry(entry, data={**entry.data, ENABLE_LIVE_EVENTS: True})
    platforms = []

    async def forward(entry, _):
        for domain, module in (("alarm_control_panel", alarm_control_panel), ("event", event)):
            platform = EntityPlatform(
                hass=hass, logger=logging.getLogger(__name__), domain=domain,
                platform_name=DOMAIN, platform=module, scan_interval=timedelta(seconds=30),
                entity_namespace=None,
            )
            platforms.append(platform)
            assert await platform.async_setup_entry(entry)

    async def unload(entry, _):
        for platform in platforms:
            await platform.async_reset()
        platforms.clear()
        return True

    def current(suffix):
        entity_id = registry.async_get_entity_id("event", DOMAIN, f"{entry.entry_id}-{suffix}")
        assert entity_id is not None
        return hass.states.get(entity_id)

    def paired(kind, area, code, **fields):
        frame = {"eventType": "cidEvent", "eventState": "active",
                 "CIDEvent": {"type": kind, "system": area, "code": code, **fields}}
        return _multipart_msg(json.dumps(frame).encode()) * 2

    ready, release = asyncio.Event(), asyncio.Event()
    summarized = asyncio.Event()
    summaries = []

    @callback
    def collect_summary(change):
        state = change.data["new_state"]
        if state is not None and state.attributes.get("event_type") in ("arm", "disarm"):
            summaries.append(state)
            if state.attributes["event_type"] == "disarm":
                summarized.set()

    async def pause():
        ready.set()
        await release.wait()

    response = _FakeResponse(chunks=[
        *(paired("armAndDisarm", area, 3401) for area in areas),
        paired("zoneAlarmTamper", 1, 1103, zone=5),
        *(paired("armAndDisarm", area, 1401) for area in areas),
        pause,
    ])
    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", return_value=panel),
            patch.object(hass.config_entries, "async_forward_entry_setups", side_effect=forward),
            patch.object(hass.config_entries, "async_unload_platforms", side_effect=unload),
            patch.object(stream_probe.aiohttp.ClientSession, "get", return_value=_FakeRequestCM(response)) as get,
        ):
            assert await integration.async_setup_entry(hass, entry)
            data = hass.data[DOMAIN][entry.entry_id]
            summary_id = current("arming-summary").entity_id
            entry.async_on_unload(async_track_state_change_event(hass, [summary_id], collect_summary))
            before = panel.calls.copy()
            await asyncio.wait_for(ready.wait(), 3)
            # The first disarm closes the arm group. No more bytes arrive
            # after the final disarm, so its group must close on the timer.
            await asyncio.wait_for(summarized.wait(), 4)
            assert [s.attributes["event_type"] for s in summaries] == ["arm", "disarm"]
            assert [s.attributes["sequence"] for s in summaries] == [1, 2]
            assert summaries[0].attributes["arming_mode"] == "away"
            assert "arming_mode" not in summaries[1].attributes
            for summary in summaries:
                assert summary.attributes["area_ids"] == list(areas)
                assert summary.attributes["area_count"] == 17
                assert not {"area_id", "zone_id", "code", "name"} & summary.attributes.keys()
            assert panel.calls == before
            get.assert_called_once()
            assert data[DATA_COORDINATOR].state == "disarmed"
            assert data[DATA_LIVE].snapshot()["events"] == 35
            assert data[DATA_LIVE].snapshot()["duplicates"] == 35
            assert data[DATA_LIVE].detail_counts() == {
                "arm": 17, "disarm": 17, "zone_matched": 1,
                "zone_unresolved": 0, "direction_unknown": 0,
            }
            all_events = current("panel-event")
            assert all_events.attributes["sequence"] == 35
            assert all_events.attributes["direction"] == "disarm"
            assert all_events.attributes["area_id"] == 17
            hub = current("last-zone-alarm")
            detector = current("zone-alarm-event-5")
            for alarm in (hub, detector):
                assert alarm.state not in ("unknown", "unavailable")
                assert alarm.attributes["event_type"] == "zone_alarm_tamper"
                assert alarm.attributes["sequence"] == 1
                assert alarm.attributes["zone_id"] == 5
                assert alarm.attributes["area_id"] == 1
                assert not {"direction", "arming_mode", "code", "name"} & alarm.attributes.keys()
            assert current("zone-alarm-event-0").state == "unknown"
            hub_id = devices.async_get_device(identifiers={(DOMAIN, panel.mac)}).id
            zone = devices.async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}-5")})
            assert zone.via_device_id == hub_id
            assert registry.async_get(hub.entity_id).device_id == hub_id
            assert registry.async_get(summary_id).device_id == hub_id
            assert registry.async_get(detector.entity_id).device_id == zone.id
            await data[DATA_COORDINATOR].async_refresh()
            assert data[DATA_COORDINATOR].state == "disarmed"
            assert current("zone-alarm-event-5").state == detector.state
            assert current("last-zone-alarm").state == hub.state
            assert await integration.async_unload_entry(hass, entry)
            await entry._async_process_on_unload(hass)
            assert response.closed and data[DATA_LIVE_TASK].done()

            # Reload against a silent stream. Restoring the previous report
            # must not generate a fresh timestamp or increment stream totals.
            ready.clear()
            quiet = _FakeResponse(chunks=[pause])
            get.return_value = _FakeRequestCM(quiet)
            assert await integration.async_setup_entry(hass, entry)
            await asyncio.wait_for(ready.wait(), 3)
            assert get.call_count == 2
            restored = hass.data[DOMAIN][entry.entry_id][DATA_LIVE]
            assert restored.snapshot()["events"] == 0
            last_summary = current("arming-summary")
            assert last_summary.entity_id == summary_id
            assert last_summary.state == summaries[-1].state
            assert last_summary.attributes["area_ids"] == list(areas)
            assert last_summary.attributes["event_type"] == "disarm"
            for suffix, previous in (("last-zone-alarm", hub), ("zone-alarm-event-5", detector)):
                latest = current(suffix)
                assert latest.entity_id == previous.entity_id
                assert latest.state == previous.state
                assert latest.attributes["zone_id"] == 5
                assert latest.attributes["area_id"] == 1
            assert await integration.async_unload_entry(hass, entry)
            await entry._async_process_on_unload(hass)
            assert quiet.closed
    finally:
        release.set()
        await hass.async_stop(force=True)
