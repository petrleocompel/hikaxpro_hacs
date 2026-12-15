"""Reproduce late executor completion with deterministic timeouts and fake panels."""

import asyncio
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components import hikvision_axpro as integration
from custom_components.hikvision_axpro.diagnostics import async_get_config_entry_diagnostics
from tools.check_v4_registry import _load
from .test_ha_lifecycle import Panel


def coordinator(hass, panel):
    return integration.HikAxProDataUpdateCoordinator(
        hass, panel, panel.mac, False, None, False, None, 30,
    )


@pytest.mark.parametrize("section", ["zone_status", "host", "batteries"])
@pytest.mark.parametrize("cancel", [True, False])
def test_abandoned_read_never_publishes(tmp_path, section, cancel):
    asyncio.run(_abandon(tmp_path, section, cancel))


async def _abandon(folder, section, cancel):
    hass, _, _ = await _load(folder)
    panel = Panel(1)
    peer = Panel(2)
    first, other = coordinator(hass, panel), coordinator(hass, peer)
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = Event()
    finished = asyncio.Event()
    original_status = first._read_status
    original_request = panel.make_request
    original_zones = panel.zone_status

    def pause():
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)

    def zones():
        result = original_zones()
        if section == "zone_status":
            pause()
        return result

    def request(endpoint, *args):
        result = original_request(endpoint, *args)
        if section == endpoint.rsplit("/", 1)[-1]:
            pause()
        return result

    def host():
        panel.calls.append("host")
        if section == "host":
            pause()
        return {"HostStatus": {"faultNum": 45}}

    def worker(read):
        try:
            return original_status(read)
        finally:
            loop.call_soon_threadsafe(finished.set)

    try:
        panel.zones = [{"Zone": {"id": 0, "temperature": 17}}]
        await first._async_update_data()
        previous = first.zones, first.host_status, first.read_ms
        expected = panel.calls[:]
        panel.calls.clear()
        panel.zones = [{"Zone": {"id": 0, "temperature": 33}}]
        deadline = asyncio.timeout(None)
        with (
            patch.object(panel, "zone_status", zones),
            patch.object(panel, "make_request", request),
            patch.object(panel, "host_status", host),
            patch.object(first, "_read_status", worker),
            patch.object(integration, "timeout", return_value=deadline),
        ):
            pending = asyncio.create_task(first._async_update_data())
            await asyncio.wait_for(started.wait(), 3)
            assert first.zones[0].temperature == 17
            if cancel:
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            else:
                deadline.reschedule(loop.time())
                with pytest.raises(integration.UpdateFailed, match="status request failed"):
                    await pending
        # The HTTP worker is still blocked. A second refresh cannot use its session.
        with pytest.raises(integration.UpdateFailed):
            await first._async_update_data()
        await other._async_update_data()
        assert peer.calls == expected
        release.set()
        await asyncio.wait_for(finished.wait(), 3)
        assert panel.calls == expected[:expected.index(section) + 1]
        assert first.zones is previous[0] and first.host_status is previous[1]
        assert first.read_ms is previous[2]
        stats = first.poll_statistics.snapshot()
        expected_failures = {"refresh": {"timeout": 1}}  # overlapping worker
        if not cancel:
            key = {"zone_status": "zones", "host": "host", "batteries": "hub_batteries"}[section]
            expected_failures[key] = {"timeout": 1}
        assert stats["failed_reads"] == expected_failures
        assert stats["optional_errors"] == {}
        assert other.poll_statistics.snapshot()["failed_reads"] == {}
        panel.calls.clear()
        await first._async_update_data()
        assert first.zones[0].temperature == 33 and panel.calls == expected
    finally:
        release.set()
        await hass.async_stop(force=True)


def test_diagnostics_measure_only_completed_status_reads(tmp_path):
    asyncio.run(_measure(tmp_path))


async def _measure(folder):
    hass, _, _ = await _load(folder)
    panel = Panel(1)
    first = coordinator(hass, panel)
    entry = SimpleNamespace(entry_id="private-id", version=2)
    hass.data[integration.DOMAIN] = {entry.entry_id: {integration.DATA_COORDINATOR: first}}
    try:
        with (
            patch.object(panel, "host_status", side_effect=TimeoutError("secret")),
            patch("custom_components.hikvision_axpro.refresh.monotonic_ns",
                  side_effect=range(0, 12_000_000, 1_000_000)),
            patch.object(integration, "monotonic_ns", side_effect=[10, 9_000_010]),
        ):
            await first.async_refresh()
        before = list(panel.calls)
        report = await async_get_config_entry_diagnostics(hass, entry)
        assert report["refresh"] == {
            "duration_ms": 9, "logical_reads": 6,
            "read_ms": dict.fromkeys(
                ["areas", "zones", "peripherals", "host", "ac_power", "hub_batteries"], 1,
            ),
        }
        assert "secret" not in repr(report)
        assert panel.calls == before
        report["refresh"]["read_ms"].clear()
        assert len(first.read_ms) == 6
        panel.fail = True
        await first.async_refresh()
        assert "refresh" not in await async_get_config_entry_diagnostics(hass, entry)
    finally:
        await hass.async_stop(force=True)


def test_abandoned_setup_stops_after_the_current_request(tmp_path):
    asyncio.run(_stop_setup(tmp_path))


async def _stop_setup(folder):
    from .test_ha_lifecycle import _entry

    hass, _, _ = await _load(folder)
    panel = Panel(1)
    entry = _entry(panel, 1)
    hass.config_entries._entries[entry.entry_id] = entry
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = Event()
    finished = asyncio.Event()
    request = panel.make_request
    initialize = integration.HikAxProDataUpdateCoordinator.init_device

    def pause(endpoint, *args):
        result = request(endpoint, *args)
        if endpoint.endswith("/zones"):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
        return result

    def worker(self, read):
        try:
            initialize(self, read)
        finally:
            loop.call_soon_threadsafe(finished.set)

    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", return_value=panel),
            patch.object(panel, "make_request", pause),
            patch.object(integration.HikAxProDataUpdateCoordinator, "init_device", worker),
            patch.object(hass.config_entries, "async_forward_entry_setups") as forward,
        ):
            pending = asyncio.create_task(integration.async_setup_entry(hass, entry))
            await asyncio.wait_for(started.wait(), 3)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            release.set()
            await asyncio.wait_for(finished.wait(), 3)
            assert panel.calls == ["interface", "deviceInfo", "zones"]
            assert entry.entry_id not in hass.data.get(integration.DOMAIN, {})
            forward.assert_not_called()
    finally:
        release.set()
        await hass.async_stop(force=True)
