"""One-shot observations use the real HA lifecycle and an offline stream."""

import asyncio
from datetime import timedelta
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import EntityPlatform

from custom_components import hikvision_axpro as integration
from custom_components.hikvision_axpro import button, diagnostics, sensor, stream_observation
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DATA_STREAM, DOMAIN
from tools.check_v4_registry import _load

from .test_ha_lifecycle import Panel, _entry
from .test_stream_probe import _FakeRequestCM, _FakeResponse, _multipart_msg


def test_observation_lifecycle(tmp_path, caplog):
    asyncio.run(_exercise(tmp_path))
    assert "secret-payload" not in caplog.text


async def _exercise(folder):
    hass, _, registry = await _load(folder)
    panels = [Panel(1), Panel(2)]
    entries = [_entry(panel, i) for i, panel in enumerate(panels, 1)]
    clients = {panel.host: panel for panel in panels}
    platforms = {}
    buttons = {}
    extended = {}
    stops = {}
    started = asyncio.Event()
    release = asyncio.Event()
    closed = asyncio.Event()
    clock = [1000.0]
    counter = stream_observation.COUNT_KEYS[0]

    async def observe(client, counts, *, extended, on_message):
        assert client is panels[0]
        started.set()
        try:
            counts[counter] = 2
            counts["secret-payload"] = 1
            counts[stream_observation.COUNT_KEYS[1]] = "secret-payload"
            await release.wait()
            return "time_limit"
        finally:
            closed.set()

    async def forward(entry, _platforms):
        platforms[entry.entry_id] = []
        for domain, module in (("sensor", sensor), ("button", button)):
            platform = EntityPlatform(
                hass=hass, logger=logging.getLogger(__name__), domain=domain,
                platform_name=DOMAIN, platform=module, scan_interval=timedelta(seconds=30),
                entity_namespace=None,
            )
            platforms[entry.entry_id].append(platform)
            assert await platform.async_setup_entry(entry)
            if domain == "button":
                # Both test panels lack one-key alarm capabilities.
                registered = {item.unique_id: item for item in platform.entities.values()}
                key = entry.entry_id
                assert len(registered) == 3
                buttons[key] = registered[f"{key}-stream-probe-start"]
                extended[key] = registered[f"{key}-stream-probe-extended"]
                stops[key] = registered[f"{key}-stream-probe-stop"]

    async def unload(entry, _platforms):
        for platform in platforms.pop(entry.entry_id):
            await platform.async_reset()
        return True

    def state(entry):
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}-stream-probe-status"
        )
        return hass.states.get(entity_id)

    async def report(entry):
        return await diagnostics.async_get_config_entry_diagnostics(hass, entry)

    first, second = entries
    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", side_effect=lambda host, *a, **k: clients[host]),
            patch.object(hass.config_entries, "async_forward_entry_setups", side_effect=forward),
            patch.object(hass.config_entries, "async_unload_platforms", side_effect=unload),
            patch.object(stream_observation, "observe_stream", side_effect=observe) as read,
            patch.object(stream_observation, "monotonic", side_effect=lambda: clock[0]),
        ):
            for entry in entries:
                hass.config_entries._entries[entry.entry_id] = entry
                assert await integration.async_setup_entry(hass, entry)
                assert state(entry).state == "idle"
                assert "event_stream" not in await report(entry)
            first_button = buttons[first.entry_id]
            other_button = buttons[second.entry_id]
            assert first_button.unique_id != other_button.unique_id
            assert first_button.entity_category == "diagnostic"
            assert first_button.registry_entry.device_id == registry.async_get(state(first).entity_id).device_id
            assert state(first).entity_id != state(second).entity_id
            read.assert_not_called()
            baseline = [panel.calls.copy() for panel in panels]
            await first_button.async_press()
            assert state(first).state == "running"
            for target in (first_button, other_button):
                with pytest.raises(ServiceValidationError) as err:
                    await target.async_press()
                assert err.value.translation_key == "stream_busy"
            await asyncio.wait_for(started.wait(), 2)
            assert state(second).state == "idle"
            current = (await report(first))["event_stream"]
            assert current["limit_seconds"] == 120
            assert current["counts"][counter] == 2 and "secret-payload" not in json.dumps(current)
            current["counts"].clear()
            assert (await report(first))["event_stream"]["counts"][counter] == 2
            release.set()
            obs = hass.data[DOMAIN][first.entry_id][DATA_STREAM]
            await obs._task
            assert closed.is_set() and state(first).state == "time_limit"
            assert state(first).attributes[counter] == 2
            assert "secret-payload" not in str(state(first))
            assert [panel.calls for panel in panels] == baseline
            assert read.await_count == 1

            other_obs = hass.data[DOMAIN][second.entry_id][DATA_STREAM]
            read.side_effect = ValueError("secret-payload")
            await other_button.async_press()
            await other_obs._task
            assert state(second).state == "connection_error"
            assert "secret-payload" not in json.dumps(await report(second))
            assert state(first).state == "time_limit"

            clock[0] += 299
            with pytest.raises(ServiceValidationError) as err:
                await first_button.async_press()
            assert err.value.translation_key == "stream_cooldown"
            clock[0] += 1
            coordinator = hass.data[DOMAIN][first.entry_id][DATA_COORDINATOR]
            coordinator.last_update_success = False
            with pytest.raises(ServiceValidationError) as err:
                await first_button.async_press()
            assert err.value.translation_key == "stream_unavailable"
            coordinator.last_update_success = True
            read.side_effect = observe
            release.clear()
            started.clear()
            closed.clear()
            await first_button.async_press()
            await asyncio.wait_for(started.wait(), 2)
            assert await integration.async_unload_entry(hass, first)
            assert closed.is_set() and obs._task.cancelled()
            await first._async_process_on_unload(hass)
            with pytest.raises(ServiceValidationError):
                await first_button.async_press()
            assert await integration.async_setup_entry(hass, first)
            assert state(first).state == "idle"
            with pytest.raises(ServiceValidationError) as err:
                await buttons[first.entry_id].async_press()
            assert err.value.translation_key == "stream_cooldown"
            assert read.await_count == 3
            assert panels[1].calls == baseline[1]

            # Exercise the entire HA button -> client -> parser -> sensor path,
            # intercepting only the physical HTTP request.
            from custom_components.hikvision_axpro import stream_probe

            clock[0] += 300
            read.side_effect = stream_probe.observe_stream
            panels[0]._cookie = "WebSession=secret-payload"
            panels[0].user_level = 1
            body = _multipart_msg(
                b'{"eventType":"cidEvent","eventState":"active",'
                b'"CIDEvent":{"type":"zoneAlarmTamper","zone":42,"code":1103,"system":0,'
                b'"name":"secret-payload"}}'
            ) + b"--MIME_boundary--\r\n"
            response = _FakeResponse(chunks=[body[:6], body[6:]])
            sample = hass.data[DOMAIN][first.entry_id][DATA_STREAM]
            before = panels[0].calls.copy()
            with patch.object(
                stream_probe.aiohttp.ClientSession, "get", return_value=_FakeRequestCM(response)
            ) as request:
                await buttons[first.entry_id].async_press()
                await sample._task
                request.assert_called_once()
            assert response.closed and state(first).state == "complete"
            assert state(first).attributes["cid_zone_alarm_tamper"] == 1
            result = (await report(first))["event_stream"]
            assert result["counts"]["cid_zone_alarm_tamper"] == 1
            assert result["cid_fields"]["active"]["zone"] == 1
            assert result["cid_fields"]["active"]["zone_alarm_tamper"] == 1
            assert "secret-payload" not in json.dumps(result) + str(state(first))
            assert panels[0].calls == before
            assert state(second).state == "connection_error"

            # A long test handles a quiet interval and a single active message.
            # Only the manual stop for this particular entry can interrupt it.
            clock[0] += 300
            coordinator = hass.data[DOMAIN][first.entry_id][DATA_COORDINATOR]
            started.clear()
            release.clear()

            async def block():
                started.set()
                await release.wait()

            inactive = _multipart_msg(b'{"eventType":"cidEvent","eventState":"inactive"}')
            long_response = _FakeResponse(chunks=[inactive, body.split(b"--MIME_boundary--")[0], block])
            with patch.object(
                stream_probe.aiohttp.ClientSession, "get", return_value=_FakeRequestCM(long_response)
            ) as request:
                await extended[first.entry_id].async_press()
                await asyncio.wait_for(started.wait(), 2)
                assert state(first).state == "running"
                assert state(first).attributes["cid_zone_alarm_tamper"] == 1
                assert state(first).attributes["cid_inactive"] == 1
                assert (await report(first))["event_stream"]["limit_seconds"] == 900
                await stops[second.entry_id].async_press()
                assert not long_response.closed
                # One ordinary scheduled sample can corroborate an event.
                clock[0] += 10
                panels[0].areas = [{"SubSys": {"id": 1, "alarm": True, "arming": "away"}}]
                panels[0].zones = [{"Zone": {"id": 0, "alarm": True, "status": "trigger"}}]
                await coordinator.async_refresh()
                before += ["areas", "zone_status", "exDevStatus", "host", "acPowerStatus", "batteries"]
                assert panels[0].calls == before
                clock[0] += 1
                coordinator.last_update_success = False
                coordinator.async_update_listeners()
                assert stops[first.entry_id].available
                await stops[first.entry_id].async_press()
                assert long_response.closed
                request.assert_called_once()
            assert state(first).state == "stopped"
            frozen = (await report(first))["event_stream"]
            assert frozen["elapsed_ms"] == 11000
            assert frozen["poll_samples"]["successes"] == 1
            assert frozen["poll_samples"]["failures"] == 1
            assert frozen["poll_samples"]["signals"] == {
                key: {"count": 1, "first_ms": 10000, "last_ms": 10000}
                for key in ("zone_alarm", "zone_trigger", "area_alarm")
            }
            assert frozen["cid_fields"]["inactive"] == {"no_container": 1}
            assert frozen["counts"]["cid_zone_alarm_tamper"] == 1
            assert frozen["sample_1103"]["active"]["count"] == 1
            assert "secret-payload" not in json.dumps(frozen)
            clock[0] += 300
            coordinator.last_update_success = True
            coordinator.async_update_listeners()
            await stops[first.entry_id].async_press()
            assert (await report(first))["event_stream"] == frozen
            assert panels[0].calls == before
            # Pressing Stop before the background task gets CPU must also work.
            reads = read.await_count
            await extended[first.entry_id].async_press()
            await stops[first.entry_id].async_press()
            assert read.await_count == reads
            assert state(first).state == "stopped"
            assert not any((await report(first))["event_stream"]["counts"].values())
            for entry in entries:
                assert await integration.async_unload_entry(hass, entry)
                await entry._async_process_on_unload(hass)
    finally:
        release.set()
        await hass.async_stop(force=True)


def test_all_observation_statuses_are_translated():
    component = Path(stream_observation.__file__).parent
    for path in (component / "strings.json", *(component / "translations").glob("*.json")):
        data = json.loads(path.read_text())
        states = data["entity"]["sensor"]["stream_probe"]["state"]
        assert set(states) == set(stream_observation.StreamObservation.statuses)
