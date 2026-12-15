"""Synthetic offline tests for host-first AC polling (Alpha 6 section 1)."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components import hikvision_axpro as integration
from custom_components.hikvision_axpro import diagnostics
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN
from custom_components.hikvision_axpro.host_diagnostics import (
    AC_SOURCE_INVALID,
    AC_SOURCE_MISSING,
    AC_SOURCE_REQUEST_FAILED,
    AC_SOURCE_SKIPPED,
    AC_SOURCE_STATUSES,
    AC_SOURCE_VALID,
    classify_ac_sources,
    classify_direct_ac,
)
from custom_components.hikvision_axpro.host_entities import HikAcPowerBinary
from custom_components.hikvision_axpro.poll_comparison import (
    COMPARISON_LABELS,
    COMPARISON_SKIPPED,
    COMPARISON_UNAVAILABLE,
    compare_poll_sources,
)
from custom_components.hikvision_axpro.refresh import READ_SECTIONS
from tools.check_v4_registry import _load
from .test_ha_lifecycle import _entry

FIVE_READS = ["areas", "zone_status", "exDevStatus", "host", "batteries"]
SIX_READS = ["areas", "zone_status", "exDevStatus", "host", "acPowerStatus", "batteries"]
FIVE_SECTIONS = tuple(section for section in READ_SECTIONS if section != "ac_power")


class _HostFirstPanel:
    """In-memory synthetic panel for host-first AC and fallback tests."""

    def __init__(self, number: int = 1) -> None:
        self.host = f"192.0.2.{40 + number}"
        self.mac = f"00:11:22:33:66:0{number}"
        self.calls: list[str] = []
        self.host_payload: object = {
            "AlarmHostStatus": {
                "HostStatus": {"faultNum": 0, "tamperEvident": False, "ACConnect": True},
                "BatteryList": [{"Battery": {"id": 0, "percent": 90, "status": "normal", "voltage": 12}}],
                "ExDevStatus": {"RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}]},
            }
        }
        self.host_error: Exception | None = None
        self.ac_payload: object = {"ACPowerStatus": {"connect": "normal"}}
        self.ac_status: int = 200
        self.ac_error: Exception | None = None
        self.battery_payload: object = {
            "BatteryList": [{"Battery": {"id": 0, "percent": 90, "status": "normal", "voltage": 12}}]
        }
        self.battery_error: Exception | None = None
        self.fail_required: Exception | None = None

    def get_interface_mac_address(self, number: int) -> str:
        assert number == 1
        self.calls.append("interface")
        return self.mac

    def build_url(self, url: str, as_json: bool) -> str:
        return url

    def make_request(self, endpoint: str, method: str, data, as_json: bool):
        assert method == "GET" and data is None
        name = endpoint.rsplit("/", 1)[-1]
        self.calls.append(name)
        if name == "exDevStatus" and self.fail_required is not None:
            raise self.fail_required
        if name == "acPowerStatus":
            if self.ac_error is not None:
                raise self.ac_error
            payload = deepcopy(self.ac_payload)
            return SimpleNamespace(status_code=self.ac_status, json=lambda: payload, text="")
        if name == "batteries":
            if self.battery_error is not None:
                raise self.battery_error
            payload = deepcopy(self.battery_payload)
            return SimpleNamespace(status_code=200, json=lambda: payload, text="")
        content = {
            "deviceInfo": {},
            "zones": {"List": []},
            "outputs": {},
            "capabilities": {"HostControlCap": {}},
            "exDevStatus": {"ExDevStatus": {"RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}]}},
        }[name]
        return SimpleNamespace(
            status_code=200,
            json=lambda: deepcopy(content),
            text="<DeviceInfo><deviceName>private-panel</deviceName><model>private-model</model></DeviceInfo>",
        )

    def peripherals_status(self):
        return self.make_request("exDevStatus", "GET", None, True).json()

    def subsystem_status(self):
        self.calls.append("areas")
        return {"SubSysList": [{"SubSys": {"id": 1, "alarm": False, "arming": "disarm"}}]}

    def zone_status(self):
        self.calls.append("zone_status")
        return {"ZoneList": [{"Zone": {"id": 0, "name": "private-zone", "status": "online"}}]}

    def host_status(self):
        self.calls.append("host")
        if self.host_error is not None:
            raise self.host_error
        return deepcopy(self.host_payload)


def _assert_private(report: dict, panel: _HostFirstPanel, entry_id: str) -> None:
    blob = json.dumps(report)
    for forbidden in (
        "private", "secret", panel.host, panel.mac, entry_id,
        "normal", "break", "should-not-run",
    ):
        assert forbidden not in blob


def test_skipped_labels_and_allowlists():
    assert AC_SOURCE_SKIPPED == "skipped"
    assert AC_SOURCE_SKIPPED in AC_SOURCE_STATUSES
    assert COMPARISON_SKIPPED == "skipped"
    assert COMPARISON_SKIPPED in COMPARISON_LABELS["ac_power"]
    assert COMPARISON_SKIPPED not in COMPARISON_LABELS["hub_batteries"]
    assert COMPARISON_SKIPPED not in COMPARISON_LABELS["peripherals"]

    assert classify_direct_ac(None, skipped=True) == AC_SOURCE_SKIPPED
    assert classify_direct_ac({"ACPowerStatus": {"connect": "normal"}}, skipped=True) == AC_SOURCE_SKIPPED
    assert classify_direct_ac(None, request_failed=True, skipped=True) == AC_SOURCE_SKIPPED
    assert classify_ac_sources(
        None, {"HostStatus": {"ACConnect": False}}, direct_skipped=True
    ) == {"direct": AC_SOURCE_SKIPPED, "host": AC_SOURCE_VALID}
    assert compare_poll_sources(
        {"AlarmHostStatus": {"HostStatus": {"ACConnect": False}}},
        None,
        None,
        None,
        ac_skipped=True,
    )["ac_power"] == COMPARISON_SKIPPED


@pytest.mark.parametrize("ac_value", [True, False])
@pytest.mark.parametrize(
    ("shape_name", "make_host"),
    [
        (
            "nested",
            lambda val: {
                "AlarmHostStatus": {
                    "HostStatus": {"faultNum": 0, "tamperEvident": False, "ACConnect": val},
                    "BatteryList": [{"Battery": {"id": 0, "percent": 90, "status": "normal", "voltage": 12}}],
                    "ExDevStatus": {"RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}]},
                }
            },
        ),
        ("legacy", lambda val: {"HostStatus": {"faultNum": 0, "tamperEvident": False, "ACConnect": val}}),
        ("flat", lambda val: {"faultNum": 0, "tamperEvident": False, "ACConnect": val}),
    ],
)
def test_supported_host_shapes_skip_direct_ac_on_setup_and_refresh(
    tmp_path, shape_name, make_host, ac_value
):
    asyncio.run(_exercise_supported_shape(tmp_path, make_host(ac_value), ac_value))


async def _exercise_supported_shape(folder, host_payload, expected_ac: bool):
    hass, _, _ = await _load(folder)
    panel = _HostFirstPanel(1)
    panel.host_payload = host_payload
    # Guard: if direct AC were erroneously called, fail loudly.
    panel.ac_error = AssertionError("should-not-run direct AC")
    entry = _entry(panel, 1)
    hass.config_entries._entries[entry.entry_id] = entry

    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", return_value=panel),
            patch.object(hass.config_entries, "async_forward_entry_setups", new=AsyncMock(return_value=True)),
        ):
            assert await integration.async_setup_entry(hass, entry)
            coord = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
            assert panel.calls == [
                "interface", "deviceInfo", "zones", "outputs", "capabilities", *FIVE_READS,
            ]
            entity = HikAcPowerBinary(coord, entry.entry_id)
            assert entity.available is True
            assert entity.is_on is expected_ac
            assert coord.ac_power_status is None

            report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            _assert_private(report, panel, entry.entry_id)
            assert report["refresh"]["logical_reads"] == 5
            assert set(report["refresh"]["read_ms"]) == set(FIVE_SECTIONS)
            assert "ac_power" not in report["refresh"]["read_ms"]
            assert "ac_power" not in report["poll_statistics"]["avg_read_ms"]
            assert report["ac_sources"] == {"direct": AC_SOURCE_SKIPPED, "host": AC_SOURCE_VALID}
            assert report["poll_comparison"]["ac_power"] == COMPARISON_SKIPPED

            # Subsequent refresh also stays on 5 reads and tracks True <-> False host changes.
            panel.calls.clear()
            flipped = not expected_ac
            if "AlarmHostStatus" in host_payload:
                panel.host_payload = deepcopy(host_payload)
                panel.host_payload["AlarmHostStatus"]["HostStatus"]["ACConnect"] = flipped
            elif "HostStatus" in host_payload:
                panel.host_payload = deepcopy(host_payload)
                panel.host_payload["HostStatus"]["ACConnect"] = flipped
            else:
                panel.host_payload = deepcopy(host_payload)
                panel.host_payload["ACConnect"] = flipped

            await coord.async_refresh()
            assert panel.calls == FIVE_READS
            assert coord.ac_power_status is None
            assert entity.available is True
            assert entity.is_on is flipped
            report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            assert report["refresh"]["logical_reads"] == 5
            assert "ac_power" not in report["poll_statistics"]["avg_read_ms"]
            assert report["poll_statistics"]["ac_sources"]["direct"][AC_SOURCE_SKIPPED] == 2
            assert report["poll_statistics"]["poll_comparison"]["ac_power"][COMPARISON_SKIPPED] == 2
    finally:
        await entry._async_process_on_unload(hass)
        await hass.async_stop(force=True)


@pytest.mark.parametrize(
    ("host_payload", "host_error", "expected_host_label"),
    [
        ({"AlarmHostStatus": {"HostStatus": {"faultNum": 0}}}, None, AC_SOURCE_MISSING),
        ({"AlarmHostStatus": {"BatteryList": []}}, None, AC_SOURCE_MISSING),
        ({"HostStatus": {"faultNum": 0}}, None, AC_SOURCE_MISSING),
        ({"faultNum": 0}, None, AC_SOURCE_MISSING),
        ({}, None, AC_SOURCE_MISSING),
        (None, None, AC_SOURCE_MISSING),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": 1}}}, None, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": 0}}}, None, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": "true"}}}, None, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": None}}}, None, AC_SOURCE_INVALID),
        ({"HostStatus": {"ACConnect": "false"}}, None, AC_SOURCE_INVALID),
        ({"ACConnect": 1}, None, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": "ok", "ACConnect": True}, None, AC_SOURCE_INVALID),
        ({"HostStatus": None, "ACConnect": True}, None, AC_SOURCE_INVALID),
        ([], None, AC_SOURCE_INVALID),
        (None, TimeoutError("secret-host-timeout"), AC_SOURCE_REQUEST_FAILED),
        (None, ConnectionError("secret-host-reset"), AC_SOURCE_REQUEST_FAILED),
    ],
)
def test_missing_invalid_or_failed_host_falls_back_once_to_direct_ac(
    tmp_path, host_payload, host_error, expected_host_label
):
    asyncio.run(
        _exercise_fallback_case(tmp_path, host_payload, host_error, expected_host_label)
    )


async def _exercise_fallback_case(folder, host_payload, host_error, expected_host_label: str):
    hass, _, _ = await _load(folder)
    panel = _HostFirstPanel(1)
    panel.host_payload = host_payload
    panel.host_error = host_error
    panel.ac_payload = {"ACPowerStatus": {"connect": "break"}}
    coord = integration.HikAxProDataUpdateCoordinator(
        hass, panel, panel.mac, False, None, False, None, 30,
    )
    entry = SimpleNamespace(entry_id="private-fallback-entry", version=2)
    hass.data[DOMAIN] = {entry.entry_id: {DATA_COORDINATOR: coord}}

    try:
        await coord.async_refresh()
        assert coord.last_update_success is True
        assert panel.calls == SIX_READS
        assert panel.calls.count("acPowerStatus") == 1
        entity = HikAcPowerBinary(coord, entry.entry_id)
        assert entity.available is True
        assert entity.is_on is False
        assert coord.ac_power_status == {"ACPowerStatus": {"connect": "break"}}

        before = panel.calls.copy()
        report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        assert panel.calls == before
        _assert_private(report, panel, entry.entry_id)
        assert report["refresh"]["logical_reads"] == 6
        assert "ac_power" in report["refresh"]["read_ms"]
        assert "ac_power" in report["poll_statistics"]["avg_read_ms"]
        assert report["ac_sources"] == {"direct": AC_SOURCE_VALID, "host": expected_host_label}
        assert report["poll_comparison"]["ac_power"] == COMPARISON_UNAVAILABLE
    finally:
        await hass.async_stop(force=True)


def test_transitions_both_directions_clear_stale_direct_and_exclude_skipped_timings(tmp_path):
    asyncio.run(_exercise_transitions_and_timings(tmp_path))


async def _exercise_transitions_and_timings(folder):
    hass, _, _ = await _load(folder)
    panel = _HostFirstPanel(2)
    entry = _entry(panel, 2)
    hass.config_entries._entries[entry.entry_id] = entry

    # 5 accepted cycles:
    # 1. Fallback (6 reads): host missing ACConnect, direct "normal" -> True (ac_power=50ms)
    # 2. Host-first (5 reads): host ACConnect=False, stale direct MUST be cleared -> False
    # 3. Fallback (6 reads): host omits ACConnect, direct fails -> None (never reuse prior host False) (ac_power=70ms)
    # 4. Fallback (6 reads): host fails, direct "break" -> False (ac_power=90ms)
    # 5. Host-first (5 reads): host ACConnect=True, stale direct False MUST be cleared -> True
    batches = [
        [10, 20, 30, 40, 50, 60],  # 6 reads
        [12, 22, 32, 42, 62],      # 5 reads (ac_power skipped)
        [14, 24, 34, 44, 70, 64],  # 6 reads
        [16, 26, 36, 46, 90, 66],  # 6 reads
        [18, 28, 38, 48, 68],      # 5 reads (ac_power skipped)
    ]
    totals = [210, 170, 250, 280, 200]
    read_ns = [tick for batch in batches for ms in batch for tick in (0, ms * 1_000_000)]
    total_ns = [tick for ms in totals for tick in (0, ms * 1_000_000)]
    read_iter = iter(read_ns)
    total_iter = iter(total_ns)

    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", return_value=panel),
            patch.object(hass.config_entries, "async_forward_entry_setups", new=AsyncMock(return_value=True)),
            patch("custom_components.hikvision_axpro.refresh.monotonic_ns", side_effect=lambda: next(read_iter)),
            patch.object(integration, "monotonic_ns", side_effect=lambda: next(total_iter)),
        ):
            # Cycle 1 (setup): fallback 6 reads, direct True.
            panel.host_payload = {"AlarmHostStatus": {"HostStatus": {"faultNum": 0}}}
            panel.ac_payload = {"ACPowerStatus": {"connect": "normal"}}
            assert await integration.async_setup_entry(hass, entry)
            coord = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
            entity = HikAcPowerBinary(coord, entry.entry_id)
            assert panel.calls[-6:] == SIX_READS
            assert coord.ac_power_status == {"ACPowerStatus": {"connect": "normal"}}
            assert entity.available is True and entity.is_on is True
            report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            assert report["refresh"]["logical_reads"] == 6
            assert report["ac_sources"] == {"direct": AC_SOURCE_VALID, "host": AC_SOURCE_MISSING}
            assert report["poll_comparison"]["ac_power"] == COMPARISON_UNAVAILABLE

            # Cycle 2: 6 -> 5 reads; host False MUST clear stale direct True without calling direct AC.
            panel.calls.clear()
            panel.host_payload = {"AlarmHostStatus": {"HostStatus": {"ACConnect": False}}}
            panel.ac_error = AssertionError("should-not-run direct AC")
            await coord.async_refresh()
            assert panel.calls == FIVE_READS
            assert coord.ac_power_status is None
            assert entity.available is True and entity.is_on is False
            report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            assert report["refresh"]["logical_reads"] == 5
            assert "ac_power" not in report["refresh"]["read_ms"]
            assert report["ac_sources"] == {"direct": AC_SOURCE_SKIPPED, "host": AC_SOURCE_VALID}
            assert report["poll_comparison"]["ac_power"] == COMPARISON_SKIPPED
            # Denominator for ac_power is still 1 (50.0), not 2!
            assert report["poll_statistics"]["avg_read_ms"]["ac_power"] == 50.0

            # Cycle 3: 5 -> 6 reads; host missing + direct fails -> unavailable (never reuse prior host False).
            panel.calls.clear()
            panel.host_payload = {"AlarmHostStatus": {"HostStatus": {"faultNum": 0}}}
            panel.ac_error = TimeoutError("secret-ac-timeout 192.0.2.42")
            await coord.async_refresh()
            assert panel.calls == SIX_READS
            assert coord.ac_power_status is None
            assert entity.available is False and entity.is_on is None
            report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            _assert_private(report, panel, entry.entry_id)
            assert report["refresh"]["logical_reads"] == 6
            assert report["ac_sources"] == {"direct": AC_SOURCE_REQUEST_FAILED, "host": AC_SOURCE_MISSING}
            assert report["poll_comparison"]["ac_power"] == COMPARISON_UNAVAILABLE
            assert report["poll_statistics"]["avg_read_ms"]["ac_power"] == 60.0  # (50 + 70) / 2

            # Cycle 4: host fails + direct False -> 6 reads, direct False wins.
            panel.calls.clear()
            panel.host_error = ConnectionError("secret-host-down")
            panel.ac_error = None
            panel.ac_payload = {"ACPowerStatus": {"connect": "break"}}
            await coord.async_refresh()
            assert panel.calls == SIX_READS
            assert coord.ac_power_status == {"ACPowerStatus": {"connect": "break"}}
            assert entity.available is True and entity.is_on is False
            report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            _assert_private(report, panel, entry.entry_id)
            assert report["ac_sources"] == {"direct": AC_SOURCE_VALID, "host": AC_SOURCE_REQUEST_FAILED}

            # Cycle 5: 6 -> 5 reads; flat host True clears stale direct False.
            panel.calls.clear()
            panel.host_error = None
            panel.host_payload = {"ACConnect": True}
            panel.ac_error = AssertionError("should-not-run direct AC")
            await coord.async_refresh()
            assert panel.calls == FIVE_READS
            assert coord.ac_power_status is None
            assert entity.available is True and entity.is_on is True

            before = panel.calls.copy()
            final = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            assert panel.calls == before
            _assert_private(final, panel, entry.entry_id)
            stats = final["poll_statistics"]
            assert stats["successes"] == 5
            assert stats["failures"] == 0
            assert stats["avg_duration_ms"] == round(sum(totals) / 5, 2)
            assert stats["avg_read_ms"] == {
                "areas": 14.0,
                "zones": 24.0,
                "peripherals": 34.0,
                "host": 44.0,
                "ac_power": 70.0,  # (50 + 70 + 90) / 3, NOT / 5
                "hub_batteries": 64.0,
            }
            assert stats["ac_sources"] == {
                "direct": {"valid": 2, "missing": 0, "invalid": 0, "request_failed": 1, "skipped": 2},
                "host": {"valid": 2, "missing": 2, "invalid": 0, "request_failed": 1, "skipped": 0},
            }
            assert stats["poll_comparison"]["ac_power"] == {
                "match": 0, "different": 0, "unavailable": 3, "skipped": 2,
            }
    finally:
        await entry._async_process_on_unload(hass)
        await hass.async_stop(force=True)


def test_independent_optional_and_required_failures_preserve_host_first_behavior(tmp_path):
    asyncio.run(_exercise_independent_failures(tmp_path))


async def _exercise_independent_failures(folder):
    hass, _, _ = await _load(folder)
    panel = _HostFirstPanel(3)
    coord = integration.HikAxProDataUpdateCoordinator(
        hass, panel, panel.mac, False, None, False, None, 30,
    )
    entry = SimpleNamespace(entry_id="private-indep-entry", version=2)
    hass.data[DOMAIN] = {entry.entry_id: {DATA_COORDINATOR: coord}}
    entity = HikAcPowerBinary(coord, entry.entry_id)

    try:
        # 1. Host valid + hub_batteries fails -> still 5 reads (direct AC skipped), AC available.
        panel.host_payload = {"HostStatus": {"ACConnect": False}}
        panel.ac_error = AssertionError("should-not-run direct AC")
        panel.battery_error = TimeoutError("secret-battery-timeout")
        await coord.async_refresh()
        assert coord.last_update_success is True
        assert panel.calls == FIVE_READS
        assert entity.available is True and entity.is_on is False
        assert coord.hub_batteries == []
        report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        _assert_private(report, panel, entry.entry_id)
        assert report["ac_sources"] == {"direct": AC_SOURCE_SKIPPED, "host": AC_SOURCE_VALID}
        assert report["poll_comparison"]["ac_power"] == COMPARISON_SKIPPED

        # 2. Both host and direct AC fail -> 6 reads, refresh still succeeds, AC unavailable.
        panel.calls.clear()
        panel.battery_error = None
        panel.host_error = ConnectionError("secret-host-error")
        panel.ac_error = TimeoutError("secret-ac-error")
        await coord.async_refresh()
        assert coord.last_update_success is True
        assert panel.calls == SIX_READS
        assert entity.available is False and entity.is_on is None
        report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        _assert_private(report, panel, entry.entry_id)
        assert report["ac_sources"] == {
            "direct": AC_SOURCE_REQUEST_FAILED, "host": AC_SOURCE_REQUEST_FAILED,
        }
        assert report["poll_comparison"]["ac_power"] == COMPARISON_UNAVAILABLE

        # 3. Required read fails -> whole refresh fails, does not alter success stats or expose stale data.
        panel.calls.clear()
        panel.host_error = None
        panel.ac_error = None
        panel.fail_required = ConnectionError("secret-required-failure")
        await coord.async_refresh()
        assert coord.last_update_success is False
        failed = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        _assert_private(failed, panel, entry.entry_id)
        assert set(failed) == {
            "schema_version", "coordinator_present", "last_update_success", "poll_statistics",
        }
        assert failed["poll_statistics"]["successes"] == 2
        assert failed["poll_statistics"]["failures"] == 1

        # 4. Recovery back to valid host True -> 5 reads, AC recovers.
        panel.calls.clear()
        panel.fail_required = None
        panel.host_payload = {"AlarmHostStatus": {"HostStatus": {"ACConnect": True}}}
        panel.ac_error = AssertionError("should-not-run direct AC")
        await coord.async_refresh()
        assert coord.last_update_success is True
        assert panel.calls == FIVE_READS
        assert entity.available is True and entity.is_on is True
        recovered = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        _assert_private(recovered, panel, entry.entry_id)
        assert recovered["poll_statistics"]["successes"] == 3
        assert recovered["poll_statistics"]["failures"] == 1
        assert recovered["ac_sources"] == {"direct": AC_SOURCE_SKIPPED, "host": AC_SOURCE_VALID}
    finally:
        await hass.async_stop(force=True)
