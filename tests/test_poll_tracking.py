"""Integration checks for anonymous counters published with coordinator snapshots."""

import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import patch

import hikaxpro

from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN
from custom_components.hikvision_axpro.diagnostics import async_get_config_entry_diagnostics
from tools.check_v4_registry import _load

from .test_poll_statistics import _StatsPanel
from .test_refresh_isolation import coordinator


def test_changes_require_consecutive_matches_on_one_entry(tmp_path):
    asyncio.run(_exercise_changes(tmp_path))


async def _exercise_changes(folder):
    hass, _, _ = await _load(folder)
    panel = _StatsPanel(1)
    first, peer = coordinator(hass, panel), coordinator(hass, _StatsPanel(2))
    empty = {"peripherals": 0, "hub_batteries": 0}

    async def accept(charge, percent, *, mismatch=False):
        panel.peripherals_direct["RemoteList"][0]["Remote"]["charge"] = charge
        panel.batteries_direct[0]["Battery"]["percent"] = percent
        panel.batteries_host = deepcopy(panel.batteries_direct)
        if not mismatch:
            panel.peripherals_host = deepcopy(panel.peripherals_direct)
        before = len(panel.calls)
        await first.async_refresh()
        assert first.last_update_success and len(panel.calls) - before == 5
        return first.poll_statistics.snapshot()["matched_changes"]

    try:
        assert await accept("normal", 80) == empty
        assert await accept("lowPower", 0) == {"peripherals": 1, "hub_batteries": 1}
        # A peripheral mismatch interrupts that section alone.
        assert await accept("normal", 20, mismatch=True) == {"peripherals": 1, "hub_batteries": 2}
        before = await accept("normal", 20)
        assert before == {"peripherals": 1, "hub_batteries": 2}
        panel.fail_error = ConnectionResetError("private-reset")
        await first.async_refresh()
        assert not first.last_update_success
        panel.fail_error = None
        assert await accept("lowPower", 60) == before
        assert await accept("normal", 70) == {"peripherals": 2, "hub_batteries": 3}
        fields = first.poll_statistics.snapshot()["matched_change_fields"]
        assert fields == {"peripherals": {"Remote.charge": 2}, "hub_batteries": {"percent": 3}}
        fields["peripherals"].clear()
        assert first.poll_statistics.snapshot()["matched_change_fields"]["peripherals"] == {
            "Remote.charge": 2
        }
        await peer.async_refresh()
        assert peer.poll_statistics.snapshot()["matched_changes"] == empty
        assert peer.poll_statistics.snapshot()["failed_reads"] == {}
    finally:
        await hass.async_stop(force=True)


def test_failed_cycles_and_optional_read_errors_are_separate(tmp_path, caplog):
    asyncio.run(_exercise_errors(tmp_path))
    assert "private-canary" not in caplog.text


async def _exercise_errors(folder):
    hass, _, _ = await _load(folder)
    panel = _StatsPanel(1)
    coord = coordinator(hass, panel)
    entry = SimpleNamespace(entry_id="private-canary", version=2)
    hass.data[DOMAIN] = {entry.entry_id: {DATA_COORDINATOR: coord}}

    async def report():
        before = list(panel.calls)
        data = await async_get_config_entry_diagnostics(hass, entry)
        assert panel.calls == before
        assert "private-" not in json.dumps(data)
        return data

    try:
        panel.host_error = TimeoutError("private-canary")
        panel.ac_status = 404
        panel.batteries_direct = "private-canary"
        await coord.async_refresh()
        assert coord.last_update_success and len(panel.calls) == 6
        snapshot = (await report())["poll_statistics"]
        assert snapshot["optional_errors"] == {
            "host": {"timeout": 1}, "ac_power": {"http": 1}, "hub_batteries": {"response": 1},
        }
        assert snapshot["failures"] == 0 and snapshot["failed_reads"] == {}
        snapshot["optional_errors"]["host"].clear()

        panel.fail_error = hikaxpro.errors.UnexpectedResponseCodeError(503, "private-canary")
        await coord.async_refresh()
        panel.fail_error = None
        panel.zone_override = {}
        await coord.async_refresh()
        panel.zone_override = None
        with patch.object(panel, "subsystem_status", side_effect=ConnectionError("private-canary")):
            await coord.async_refresh()
        with patch.object(panel, "zone_status", side_effect=RuntimeError("private-canary")):
            await coord.async_refresh()
        failed = await report()
        assert not failed["last_update_success"] and "refresh" not in failed
        stats = failed["poll_statistics"]
        assert stats["failures"] == 4 and stats["successes"] == 1
        assert stats["failed_reads"] == {
            "peripherals": {"http": 1}, "zones": {"response": 1, "other": 1},
            "areas": {"transport": 1},
        }
        assert stats["optional_errors"]["host"] == {"timeout": 1}
        stats["failed_reads"].clear()
        panel.host_error = None
        panel.batteries_direct = []
        await coord.async_refresh()
        data = await report()
        assert data["last_update_success"] and data["refresh"]["logical_reads"] == 5
        assert data["poll_statistics"]["failed_reads"]["peripherals"] == {"http": 1}
        assert data["poll_statistics"]["optional_errors"]["ac_power"] == {"http": 1}
    finally:
        await hass.async_stop(force=True)


def test_dropped_peripherals_cannot_confirm_changes(tmp_path):
    asyncio.run(_exercise_dropped_sections(tmp_path))


async def _exercise_dropped_sections(folder):
    hass, _, _ = await _load(folder)
    panel = _StatsPanel(1)
    coord = coordinator(hass, panel)
    try:
        for bad_section in (
            {"OutputList": [{"Output": {"id": 0, "status": "off", "tamperEvident": "false"}}]},
            {"RemoteList": [{"Remote": {"id": 0, "charge": "lowPower", "seq": []}}]},
        ):
            panel.peripherals_direct = bad_section
            panel.peripherals_host = deepcopy(bad_section)
            await coord.async_refresh()
            assert coord.last_update_success
            assert coord.poll_comparison["peripherals"] == "unavailable"
            assert coord.poll_comparison["hub_batteries"] == "match"
        assert coord.poll_statistics.snapshot()["matched_changes"]["peripherals"] == 0
    finally:
        await hass.async_stop(force=True)


def test_battery_difference_categories_are_anonymous_and_consecutive(tmp_path):
    asyncio.run(_exercise_battery_differences(tmp_path))


async def _exercise_battery_differences(folder):
    hass, _, _ = await _load(folder)
    panel = _StatsPanel(1)
    coord = coordinator(hass, panel)

    async def sample():
        before = len(panel.calls)
        await coord.async_refresh()
        assert coord.last_update_success and len(panel.calls) - before == 5
        result = coord.poll_statistics.snapshot()
        assert "private-" not in json.dumps(result)
        return result

    try:
        panel.batteries_direct.append({"Battery": {"id": 1, "voltage": 0}})
        panel.batteries_host = deepcopy(panel.batteries_direct[::-1])
        result = await sample()
        assert result["battery_differences"] == {
            "percent": 0, "voltage": 0, "status": 0, "inventory": 0, "order": 1, "other": 0,
        }
        panel.batteries_host.reverse()
        await sample()
        panel.batteries_host[0]["Battery"].update(voltage=12.0, status=None, percent=0)
        panel.batteries_host[1]["Battery"].update(voltage=False, **{"private-key": "private-value"})
        panel.batteries_host[0]["private-wrapper"] = "private-label"
        result = await sample()
        assert result["battery_differences"] == {
            "percent": 1, "voltage": 1, "status": 1, "inventory": 0, "order": 1, "other": 1,
        }
        assert result["battery_match_after_difference"] == 1
        result["battery_differences"].clear()
        panel.batteries_host = deepcopy(panel.batteries_direct[:1])
        result = await sample()
        assert result["battery_differences"]["inventory"] == 1
        assert result["battery_differences"]["voltage"] == 1
        panel.fail_error = ConnectionResetError("private-error")
        await coord.async_refresh()
        panel.fail_error = None
        panel.batteries_host = deepcopy(panel.batteries_direct)
        assert (await sample())["battery_match_after_difference"] == 1
        panel.batteries_host[0]["Battery"]["id"] = 1  # duplicate, unavailable
        assert (await sample())["battery_differences"] == result["battery_differences"]
    finally:
        await hass.async_stop(force=True)
