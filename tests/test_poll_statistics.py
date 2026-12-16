"""Synthetic tests for independent AC diagnostics and bounded poll statistics."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components import hikvision_axpro as integration
from custom_components.hikvision_axpro import (
    alarm_control_panel,
    binary_sensor,
    button,
    diagnostics,
    sensor,
    switch,
)
from custom_components.hikvision_axpro.const import DATA_COORDINATOR, DOMAIN
from custom_components.hikvision_axpro.host_diagnostics import (
    AC_SOURCE_INVALID,
    AC_SOURCE_MISSING,
    AC_SOURCE_REQUEST_FAILED,
    AC_SOURCE_SKIPPED,
    AC_SOURCE_STATUSES,
    AC_SOURCE_VALID,
    ac_power_is_on,
    classify_ac_sources,
    classify_direct_ac,
    classify_host_ac,
    extract_host_status,
)
from custom_components.hikvision_axpro.poll_comparison import (
    COMPARISON_LABELS,
    COMPARISON_SKIPPED,
    compare_poll_sources,
)
from custom_components.hikvision_axpro.poll_statistics import PollStatistics
from custom_components.hikvision_axpro.refresh import READ_SECTIONS, StatusSnapshot
from tools.check_v4_registry import _load
from .fake_panel import FakePanelBase, status_error
from .test_ha_lifecycle import _entry


@pytest.mark.parametrize(
    ("payload", "request_failed", "expected"),
    [
        ({"ACPowerStatus": {"connect": "normal"}}, False, AC_SOURCE_VALID),
        ({"ACPowerStatus": {"connect": "break"}}, False, AC_SOURCE_VALID),
        ({"ACPowerStatus": {"connect": True}}, False, AC_SOURCE_VALID),
        ({"ACPowerStatus": {"connect": False}}, False, AC_SOURCE_VALID),
        ({"ACPowerStatus": {"status": "normal"}}, False, AC_SOURCE_VALID),
        ({"AcPowerStatus": {"status": "present"}}, False, AC_SOURCE_VALID),
        ({"AcPowerStatus": {"status": "off"}}, False, AC_SOURCE_VALID),
        ({"AcPowerStatus": {"connect": "false"}}, False, AC_SOURCE_VALID),
        ({"connect": False}, False, AC_SOURCE_VALID),
        ({"status": "on"}, False, AC_SOURCE_VALID),
        (None, False, AC_SOURCE_MISSING),
        ({}, False, AC_SOURCE_MISSING),
        ({"ACPowerStatus": {}}, False, AC_SOURCE_MISSING),
        ({"AcPowerStatus": {"other": "private-val"}}, False, AC_SOURCE_MISSING),
        ({"other": 123}, False, AC_SOURCE_MISSING),
        ([], False, AC_SOURCE_INVALID),
        ("normal", False, AC_SOURCE_INVALID),
        (0, False, AC_SOURCE_INVALID),
        (1, False, AC_SOURCE_INVALID),
        ({"ACPowerStatus": "normal"}, False, AC_SOURCE_INVALID),
        ({"ACPowerStatus": None}, False, AC_SOURCE_INVALID),
        ({"ACPowerStatus": []}, False, AC_SOURCE_INVALID),
        ({"ACPowerStatus": {"connect": "private-weird"}}, False, AC_SOURCE_INVALID),
        ({"ACPowerStatus": {"connect": None}}, False, AC_SOURCE_INVALID),
        ({"ACPowerStatus": {"connect": 0}}, False, AC_SOURCE_INVALID),
        ({"ACPowerStatus": {"connect": 1}}, False, AC_SOURCE_INVALID),
        ({"AcPowerStatus": {"status": ""}}, False, AC_SOURCE_INVALID),
        ({"status": "maybe"}, False, AC_SOURCE_INVALID),
        (None, True, AC_SOURCE_REQUEST_FAILED),
        ({"ACPowerStatus": {"connect": "normal"}}, True, AC_SOURCE_REQUEST_FAILED),
    ],
)
def test_classify_direct_ac(payload, request_failed, expected):
    label = classify_direct_ac(payload, request_failed=request_failed)
    assert label == expected
    assert label in AC_SOURCE_STATUSES
    skipped_label = classify_direct_ac(payload, request_failed=request_failed, skipped=True)
    assert skipped_label == AC_SOURCE_SKIPPED
    assert skipped_label in AC_SOURCE_STATUSES


@pytest.mark.parametrize(
    ("payload", "request_failed", "expected"),
    [
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": True}}}, False, AC_SOURCE_VALID),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": False}}}, False, AC_SOURCE_VALID),
        ({"HostStatus": {"ACConnect": True}}, False, AC_SOURCE_VALID),
        ({"HostStatus": {"ACConnect": False}}, False, AC_SOURCE_VALID),
        ({"ACConnect": True}, False, AC_SOURCE_VALID),
        ({"ACConnect": False}, False, AC_SOURCE_VALID),
        (None, False, AC_SOURCE_MISSING),
        ({}, False, AC_SOURCE_MISSING),
        ({"AlarmHostStatus": {}}, False, AC_SOURCE_MISSING),
        ({"AlarmHostStatus": {"BatteryList": []}}, False, AC_SOURCE_MISSING),
        ({"AlarmHostStatus": {"HostStatus": {"faultNum": 0}}}, False, AC_SOURCE_MISSING),
        ({"HostStatus": {"faultNum": 0}}, False, AC_SOURCE_MISSING),
        ({"faultNum": 0}, False, AC_SOURCE_MISSING),
        ([], False, AC_SOURCE_INVALID),
        ("ok", False, AC_SOURCE_INVALID),
        (5, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": "ok"}, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": None}, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": []}}, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": None}}, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": "ok"}}, False, AC_SOURCE_INVALID),
        ({"HostStatus": None}, False, AC_SOURCE_INVALID),
        ({"HostStatus": "ok"}, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": "true"}}}, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": 0}}}, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": 1}}}, False, AC_SOURCE_INVALID),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": None}}}, False, AC_SOURCE_INVALID),
        ({"ACConnect": "false"}, False, AC_SOURCE_INVALID),
        (None, True, AC_SOURCE_REQUEST_FAILED),
        ({"AlarmHostStatus": {"HostStatus": {"ACConnect": False}}}, True, AC_SOURCE_REQUEST_FAILED),
    ],
)
def test_classify_host_ac(payload, request_failed, expected):
    label = classify_host_ac(payload, request_failed=request_failed)
    assert label == expected
    assert label in AC_SOURCE_STATUSES


def test_ac_classification_is_independent_and_preserves_fallback_and_comparison():
    host_false = {"AlarmHostStatus": {"HostStatus": {"ACConnect": False}}}
    host_true = {"AlarmHostStatus": {"HostStatus": {"ACConnect": True}}}

    # True and False produce identical labels (no power state leakage).
    on_labels = classify_ac_sources({"ACPowerStatus": {"connect": "normal"}}, host_true)
    off_labels = classify_ac_sources({"ACPowerStatus": {"connect": False}}, host_false)
    assert on_labels == off_labels == {"direct": "valid", "host": "valid"}

    # Direct request failure vs missing fields are distinct, while fallback still yields False.
    failed_labels = classify_ac_sources(None, host_false, direct_failed=True)
    missing_labels = classify_ac_sources({"ACPowerStatus": {}}, host_false)
    assert failed_labels == {"direct": "request_failed", "host": "valid"}
    assert missing_labels == {"direct": "missing", "host": "valid"}
    assert ac_power_is_on(None, extract_host_status(host_false)) is False
    assert ac_power_is_on({"ACPowerStatus": {}}, extract_host_status(host_false)) is False
    assert compare_poll_sources(host_false, None, None, None)["ac_power"] == "unavailable"

    # Malformed direct value is classified invalid and still blocks fallback.
    invalid_direct = {"ACPowerStatus": {"connect": "private-unknown"}}
    invalid_labels = classify_ac_sources(invalid_direct, host_true)
    assert invalid_labels == {"direct": "invalid", "host": "valid"}
    assert "private" not in json.dumps(invalid_labels)
    assert ac_power_is_on(invalid_direct, extract_host_status(host_true)) is None
    assert compare_poll_sources(host_true, None, None, invalid_direct)["ac_power"] == "unavailable"

    # Direct False still wins when host is missing, malformed, or failed.
    direct_false = {"ACPowerStatus": {"connect": "break"}}
    assert classify_ac_sources(direct_false, None, host_failed=True) == {
        "direct": "valid", "host": "request_failed",
    }
    assert ac_power_is_on(direct_false, None) is False
    assert compare_poll_sources(host_true, None, None, direct_false)["ac_power"] == "different"
    assert compare_poll_sources(host_false, None, None, direct_false)["ac_power"] == "match"

    # Deliberate skip is distinct from failure, missing data, and real comparisons.
    assert classify_ac_sources(None, host_false, direct_skipped=True) == {
        "direct": "skipped", "host": "valid",
    }
    assert compare_poll_sources(host_false, None, None, None, ac_skipped=True)["ac_power"] == COMPARISON_SKIPPED


def _fake_snapshot(
    *,
    duration_ms: int = 10,
    read_ms: dict[str, int] | None = None,
    poll_comparison: dict[str, str] | None = None,
    ac_sources: dict[str, str] | None = None,
) -> StatusSnapshot:
    return StatusSnapshot(
        sub_systems={},
        state=None,
        zone_status=SimpleNamespace(zone_list=[]),
        zones={},
        relays_status={},
        sirens={},
        keypads={},
        repeaters={},
        extensions={},
        remotes={},
        host_status=None,
        host_status_node=None,
        ac_power_status=None,
        hub_batteries=[],
        poll_comparison=poll_comparison or {},
        ac_sources=ac_sources or {},
        read_ms=read_ms if read_ms is not None else {},
        duration_ms=duration_ms,
    )


def test_poll_statistics_unit_bounded_allowlisted_and_fresh_copies():
    stats = PollStatistics()
    empty = stats.snapshot()
    assert empty["successes"] == 0
    assert empty["failures"] == 0
    assert empty["avg_duration_ms"] is None
    assert empty["avg_read_ms"] == {}
    assert set(empty["poll_comparison"]) == set(COMPARISON_LABELS)
    assert set(empty["ac_sources"]) == {"direct", "host"}

    # Failures alone do not populate averages or comparison counts.
    stats.record_failure()
    stats.record_failure()
    after_failures = stats.snapshot()
    assert after_failures["successes"] == 0
    assert after_failures["failures"] == 2
    assert after_failures["avg_duration_ms"] is None
    assert after_failures["avg_read_ms"] == {}

    # Unexpected keys, labels, negative or boolean durations are ignored (bounded allowlist).
    stats.record_success(
        _fake_snapshot(
            duration_ms=10,
            read_ms={"areas": 2, "zones": 3, "private-section": 99, "host": True, "ac_power": -1},
            poll_comparison={"ac_power": "match", "hub_batteries": "private-label", "extra": "match"},
            ac_sources={"direct": "valid", "host": "private-state", "extra": "valid"},
        )
    )
    stats.record_success(
        _fake_snapshot(
            duration_ms=11,
            read_ms={"areas": 3, "zones": 4, "ac_power": 8},
            poll_comparison={"ac_power": "different", "peripherals": "both_empty"},
            ac_sources={"direct": "request_failed", "host": "missing"},
        )
    )
    stats.record_success(
        _fake_snapshot(
            duration_ms=12,
            read_ms={"areas": 4, "zones": 5},
            poll_comparison={"ac_power": "skipped"},
            ac_sources={"direct": "skipped", "host": "valid"},
        )
    )
    snap = stats.snapshot()
    assert snap["successes"] == 3
    assert snap["failures"] == 2
    assert snap["avg_duration_ms"] == 11.0
    assert snap["avg_read_ms"] == {"areas": 3.0, "zones": 4.0, "ac_power": 8.0}
    assert snap["poll_comparison"]["ac_power"] == {
        "match": 1, "different": 1, "unavailable": 0, "skipped": 1,
    }
    assert snap["poll_comparison"]["peripherals"]["both_empty"] == 1
    assert snap["ac_sources"]["direct"] == {
        "valid": 1, "missing": 0, "invalid": 0, "request_failed": 1, "skipped": 1,
    }
    assert snap["ac_sources"]["host"] == {
        "valid": 1, "missing": 1, "invalid": 0, "request_failed": 0, "skipped": 0,
    }
    assert "private" not in json.dumps(snap)

    # Mutating the returned copy cannot mutate internal state.
    snap["avg_read_ms"].clear()
    snap["poll_comparison"]["ac_power"]["match"] = 999
    snap["ac_sources"]["direct"]["valid"] = 999
    fresh = stats.snapshot()
    assert fresh["avg_read_ms"] == {"areas": 3.0, "zones": 4.0, "ac_power": 8.0}
    assert fresh["poll_comparison"]["ac_power"]["match"] == 1
    assert fresh["ac_sources"]["direct"]["valid"] == 1

    # Bounded under many refreshes: exact key sets, no growing collections.
    for _ in range(250):
        stats.record_success(
            _fake_snapshot(
                duration_ms=12,
                read_ms=dict.fromkeys(READ_SECTIONS, 2),
                poll_comparison={
                    "ac_power": "match",
                    "hub_batteries": "match",
                    "peripherals": "match",
                },
                ac_sources={"direct": "valid", "host": "valid"},
            )
        )
    bounded = stats.snapshot()
    assert bounded["successes"] == 253
    assert set(bounded["avg_read_ms"]) == set(READ_SECTIONS)
    assert set(bounded["poll_comparison"]) == set(COMPARISON_LABELS)
    assert set(bounded["ac_sources"]) == {"direct", "host"}


class _StatsPanel(FakePanelBase):
    """In-memory synthetic panel supporting full AC/host/error scenarios with zero I/O."""

    def __init__(self, number: int) -> None:
        self.host = f"192.0.2.{10 + number}"
        self.mac = f"00:11:22:33:55:0{number}"
        self.calls: list[str] = []
        self.peripherals_direct: dict = {
            "RemoteList": [{"Remote": {"id": 0, "charge": "normal", "userNickName": "private-user"}}]
        }
        self.peripherals_host: dict = deepcopy(self.peripherals_direct)
        self.batteries_direct: list = [
            {"Battery": {"id": 0, "percent": 80, "status": "normal", "voltage": 12}}
        ]
        self.batteries_host: list = deepcopy(self.batteries_direct)
        self.host_payload: object = None
        self.use_custom_host = False
        self.host_ac: object = False
        self.host_error: Exception | None = None
        self.ac_status: int = 200
        self.ac_payload: object = {"ACPowerStatus": {"connect": "break"}}
        self.ac_error: Exception | None = None
        self.fail_error: Exception | None = None
        self.zone_override: object = None

    def peripherals_status(self):
        self.calls.append("exDevStatus")
        if self.fail_error is not None:
            raise self.fail_error
        return {"ExDevStatus": deepcopy(self.peripherals_direct)}

    def subsystem_status(self):
        self.calls.append("areas")
        return {"SubSysList": [{"SubSys": {"id": 1, "alarm": False, "arming": "disarm"}}]}

    def zone_status(self):
        self.calls.append("zone_status")
        if self.zone_override is not None:
            return self.zone_override
        return {"ZoneList": [{"Zone": {"id": 0, "name": "private-zone", "status": "online"}}]}

    def host_status(self):
        self.calls.append("host")
        if self.host_error is not None:
            raise self.host_error
        if self.use_custom_host:
            return deepcopy(self.host_payload)
        return {
            "AlarmHostStatus": {
                "HostStatus": {"faultNum": 0, "tamperEvident": False, "ACConnect": self.host_ac},
                "BatteryList": deepcopy(self.batteries_host),
                "ExDevStatus": deepcopy(self.peripherals_host),
            }
        }

    def ac_power_status(self):
        self.calls.append("acPowerStatus")
        if self.ac_error is not None:
            raise self.ac_error
        if self.ac_status != 200:
            raise status_error(self.ac_status)
        return deepcopy(self.ac_payload)

    def batteries_status(self):
        self.calls.append("batteries")
        return {"BatteryList": deepcopy(self.batteries_direct)}


def test_init_counts_once_averages_ac_diagnostics_failures_and_privacy(tmp_path):
    asyncio.run(_exercise_statistics(tmp_path))


async def _exercise_statistics(folder):
    hass, devices, _ = await _load(folder)
    panel = _StatsPanel(1)
    entry = _entry(panel, 1)
    hass.config_entries._entries[entry.entry_id] = entry
    devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, panel.mac)}
    )

    async def forward(target_entry, _platforms):
        before = panel.calls.copy()
        for module in (sensor, binary_sensor, switch, button, alarm_control_panel):
            await module.async_setup_entry(hass, target_entry, lambda *_a, **_k: None)
        assert panel.calls == before

    # Deterministic per-read and total durations across 6 accepted refreshes:
    # Refreshes 1 and 6 skip direct AC (5 reads); refreshes 2-5 fall back (6 reads).
    five_sections = tuple(section for section in READ_SECTIONS if section != "ac_power")
    read_durations_ms = [
        [10, 20, 30, 40, 60],      # init: host ACConnect=False -> 5 reads (ac_power skipped)
        [12, 22, 32, 42, 52, 62],  # refresh 2: host missing AC -> 6 reads (direct 404)
        [14, 24, 34, 44, 54, 64],  # refresh 3: host missing AC -> 6 reads (direct {})
        [16, 26, 36, 46, 56, 66],  # refresh 4: host [] -> 6 reads (direct invalid)
        [18, 28, 38, 48, 58, 68],  # refresh 5: host TimeoutError -> 6 reads (direct False)
        [20, 30, 40, 50, 70],      # refresh 6 after failures: host ACConnect=True -> 5 reads
    ]
    total_durations_ms = [220, 230, 240, 250, 260, 270]
    read_ns = []
    for batch in read_durations_ms:
        for ms in batch:
            read_ns.extend([0, ms * 1_000_000])
    total_ns = []
    for ms in total_durations_ms:
        total_ns.extend([0, ms * 1_000_000])

    # Extra read_ns ticks for the 3 failed polls (fail at exDevStatus or zones).
    read_ticks = iter(read_ns)
    total_ticks = iter(total_ns)

    def next_read_ns():
        return next(read_ticks, 0)

    def next_total_ns():
        return next(total_ticks, 0)

    status_cycle_five = ["areas", "zone_status", "exDevStatus", "host", "batteries"]
    status_cycle_six = ["areas", "zone_status", "exDevStatus", "host", "acPowerStatus", "batteries"]
    read_diag = diagnostics.async_get_config_entry_diagnostics

    def assert_private(report: dict) -> None:
        blob = json.dumps(report)
        for token in (
            "private", "secret", panel.host, panel.mac, entry.entry_id,
            "normal", "break",
        ):
            assert token not in blob

    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", return_value=panel),
            patch.object(hass.config_entries, "async_forward_entry_setups", side_effect=forward),
            patch("custom_components.hikvision_axpro.refresh.monotonic_ns", side_effect=next_read_ns),
            patch.object(integration, "monotonic_ns", side_effect=next_total_ns),
        ):
            # 1. Initial setup snapshot counted exactly once; valid host False skips direct AC.
            assert await integration.async_setup_entry(hass, entry)
            coord = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
            assert panel.calls == [
                "login", "interface", "deviceInfo", "zones", "outputs", "capabilities", *status_cycle_five,
            ]
            assert panel.calls.count("login") == 1
            before = panel.calls.copy()
            report = await read_diag(hass, entry)
            assert panel.calls == before  # zero reads on diagnostic download
            assert_private(report)
            assert report["refresh"] == {
                "duration_ms": 220,
                "logical_reads": 5,
                "read_ms": dict(zip(five_sections, read_durations_ms[0])),
            }
            assert report["poll_comparison"] == {
                "ac_power": "skipped", "hub_batteries": "match", "peripherals": "match",
            }
            assert report["ac_sources"] == {"direct": "skipped", "host": "valid"}
            assert report["poll_statistics"]["successes"] == 1
            assert report["poll_statistics"]["failures"] == 0
            assert report["poll_statistics"]["avg_duration_ms"] == 220.0
            assert "ac_power" not in report["poll_statistics"]["avg_read_ms"]
            assert coord.ac_power_status is None
            assert ac_power_is_on(coord.ac_power_status, coord.host_status_node) is False

            # 2. Host omits ACConnect -> fallback direct AC HTTP 404 -> request_failed; never reuses prior host AC.
            panel.calls.clear()
            panel.use_custom_host = True
            panel.host_payload = {
                "AlarmHostStatus": {
                    "HostStatus": {"faultNum": 0, "tamperEvident": False},
                    "BatteryList": deepcopy(panel.batteries_host),
                    "ExDevStatus": deepcopy(panel.peripherals_host),
                }
            }
            panel.ac_status = 404
            panel.ac_payload = None
            await coord.async_refresh()
            assert panel.calls == status_cycle_six
            assert ac_power_is_on(coord.ac_power_status, coord.host_status_node) is None
            report = await read_diag(hass, entry)
            assert report["refresh"]["logical_reads"] == 6
            assert report["ac_sources"] == {"direct": "request_failed", "host": "missing"}
            assert report["poll_comparison"]["ac_power"] == "unavailable"

            # 3. Host omits ACConnect + direct AC HTTP 200 missing fields ({}); peripherals differ.
            panel.calls.clear()
            panel.ac_status = 200
            panel.ac_payload = {"ACPowerStatus": {}}
            panel.peripherals_direct["RemoteList"][0]["Remote"]["charge"] = "lowPower"
            await coord.async_refresh()
            assert panel.calls == status_cycle_six
            assert ac_power_is_on(coord.ac_power_status, coord.host_status_node) is None
            report = await read_diag(hass, entry)
            assert report["ac_sources"] == {"direct": "missing", "host": "missing"}
            assert report["poll_comparison"]["peripherals"] == "different"

            # 4. Malformed direct value + malformed non-dict host + empty battery lists.
            panel.calls.clear()
            panel.ac_payload = {"ACPowerStatus": {"connect": "private-weird"}}
            panel.use_custom_host = True
            panel.host_payload = []
            panel.batteries_direct = []
            await coord.async_refresh()
            assert panel.calls == status_cycle_six
            assert ac_power_is_on(coord.ac_power_status, coord.host_status_node) is None
            report = await read_diag(hass, entry)
            assert_private(report)
            assert report["ac_sources"] == {"direct": "invalid", "host": "invalid"}
            assert report["poll_comparison"] == {
                "ac_power": "unavailable",
                "hub_batteries": "unavailable",
                "peripherals": "unavailable",
            }

            # 5. Direct valid False + host request failure (exception message must stay private).
            panel.calls.clear()
            panel.use_custom_host = False
            panel.ac_payload = {"ACPowerStatus": {"connect": False}}
            panel.host_error = TimeoutError("secret-host-timeout 192.0.2.11")
            await coord.async_refresh()
            assert panel.calls == status_cycle_six
            assert coord.ac_power_status == {"ACPowerStatus": {"connect": False}}
            assert ac_power_is_on(coord.ac_power_status, coord.host_status_node) is False
            report = await read_diag(hass, entry)
            assert_private(report)
            assert report["ac_sources"] == {"direct": "valid", "host": "request_failed"}

            # 6-8. Three different failure kinds: connection error, response error, runtime error.
            panel.host_error = None
            panel.batteries_host = []
            panel.peripherals_direct = deepcopy(panel.peripherals_host)

            with (
                patch("custom_components.hikvision_axpro.refresh.monotonic_ns", return_value=0),
                patch.object(integration, "monotonic_ns", return_value=0),
            ):
                # 6. Connection error
                panel.fail_error = ConnectionError("secret-connection-error 192.0.2.11")
                await coord.async_refresh()
                assert not coord.last_update_success

                # Failed diagnostics export: includes poll_statistics, omits stale readings, zero I/O.
                before = panel.calls.copy()
                failed_report = await read_diag(hass, entry)
                assert panel.calls == before
                assert_private(failed_report)
                assert set(failed_report) == {
                    "schema_version", "coordinator_present", "last_update_success", "poll_statistics",
                }
                for stale_key in ("refresh", "poll_comparison", "ac_sources", "counts"):
                    assert stale_key not in failed_report
                assert failed_report["poll_statistics"]["successes"] == 5
                assert failed_report["poll_statistics"]["failures"] == 1
                assert failed_report["poll_statistics"]["avg_duration_ms"] == 240.0

                # 7. Response parse error (_RESPONSE_ERRORS)
                panel.fail_error = None
                panel.zone_override = {"private-field": "private-value"}
                await coord.async_refresh()
                assert not coord.last_update_success
                assert coord.poll_statistics.failures == 2

                # 8. Unexpected RuntimeError
                panel.zone_override = None
                panel.fail_error = RuntimeError("secret-runtime-boom")
                await coord.async_refresh()
                assert not coord.last_update_success
                assert coord.poll_statistics.failures == 3
                assert coord.poll_statistics.successes == 5

            # 9. Recovery back to valid host ACConnect=True -> skips direct AC, clears stale direct False.
            # Denominators: 6 for always-run reads, 4 for direct ac_power (never 6 or 9).
            panel.fail_error = None
            panel.ac_payload = {"ACPowerStatus": {"connect": False}}
            panel.host_ac = True
            panel.calls.clear()
            await coord.async_refresh()
            assert coord.last_update_success
            assert panel.calls == status_cycle_five
            assert coord.ac_power_status is None
            assert ac_power_is_on(coord.ac_power_status, coord.host_status_node) is True
            before = panel.calls.copy()
            recovered = await read_diag(hass, entry)
            assert panel.calls == before
            assert_private(recovered)

            stats = recovered["poll_statistics"]
            assert stats["successes"] == 6
            assert stats["failures"] == 3
            assert stats["avg_duration_ms"] == round(sum(total_durations_ms) / 6, 2)
            expected_avg_read_ms = {
                "areas": round(sum(b[0] for b in read_durations_ms) / 6, 2),
                "zones": round(sum(b[1] for b in read_durations_ms) / 6, 2),
                "peripherals": round(sum(b[2] for b in read_durations_ms) / 6, 2),
                "host": round(sum(b[3] for b in read_durations_ms) / 6, 2),
                "ac_power": round(sum(b[4] for b in read_durations_ms[1:5]) / 4, 2),
                "hub_batteries": round(sum(b[-1] for b in read_durations_ms) / 6, 2),
            }
            assert stats["avg_read_ms"] == expected_avg_read_ms
            assert stats["poll_comparison"] == {
                "ac_power": {"match": 0, "different": 0, "unavailable": 4, "skipped": 2},
                "hub_batteries": {"match": 3, "different": 0, "both_empty": 1, "unavailable": 2},
                "peripherals": {"match": 3, "different": 1, "both_empty": 0, "unavailable": 2},
            }
            assert stats["ac_sources"] == {
                "direct": {"valid": 1, "missing": 1, "invalid": 1, "request_failed": 1, "skipped": 2},
                "host": {"valid": 2, "missing": 2, "invalid": 1, "request_failed": 1, "skipped": 0},
            }
            assert recovered["ac_sources"] == {"direct": "skipped", "host": "valid"}
            assert recovered["poll_comparison"] == {
                "ac_power": "skipped", "hub_batteries": "both_empty", "peripherals": "match",
            }
            assert recovered["refresh"]["logical_reads"] == 5
            assert "ac_power" not in recovered["refresh"]["read_ms"]

            # Mutating returned diagnostics leaves coordinator state untouched.
            recovered["poll_statistics"]["avg_read_ms"].clear()
            recovered["poll_statistics"]["poll_comparison"]["ac_power"]["skipped"] = 999
            recovered["ac_sources"].clear()
            again = await read_diag(hass, entry)
            assert again["poll_statistics"]["avg_read_ms"] == expected_avg_read_ms
            assert again["poll_statistics"]["poll_comparison"]["ac_power"]["skipped"] == 2
            assert again["ac_sources"] == {"direct": "skipped", "host": "valid"}
    finally:
        await entry._async_process_on_unload(hass)
        await hass.async_stop(force=True)


@pytest.mark.parametrize("cancel", [True, False])
def test_late_and_cancelled_workers_never_update_statistics(tmp_path, cancel):
    asyncio.run(_exercise_abandoned_stats(tmp_path, cancel))


async def _exercise_abandoned_stats(folder, cancel: bool):
    hass, _, _ = await _load(folder)
    panel = _StatsPanel(1)
    coord = integration.HikAxProDataUpdateCoordinator(
        hass, panel, panel.mac, False, None, False, None, 30,
    )
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = Event()
    finished = asyncio.Event()
    original_status = coord._read_status
    original_host = panel.host_status

    def slow_host():
        result = original_host()
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        return result

    def worker(read):
        try:
            return original_status(read)
        finally:
            loop.call_soon_threadsafe(finished.set)

    try:
        with (
            patch("custom_components.hikvision_axpro.refresh.monotonic_ns", side_effect=[0, 5_000_000] * 5),
            patch.object(integration, "monotonic_ns", side_effect=[0, 40_000_000]),
        ):
            await coord._async_update_data()

        baseline = coord.poll_statistics.snapshot()
        assert baseline["successes"] == 1
        assert baseline["failures"] == 0
        assert baseline["avg_duration_ms"] == 40.0

        # Change payload so any leakage from the abandoned worker is obvious.
        panel.host_ac = True
        deadline = asyncio.timeout(None)
        with (
            patch.object(panel, "host_status", slow_host),
            patch.object(coord, "_read_status", worker),
            patch.object(integration, "timeout", return_value=deadline),
            patch("custom_components.hikvision_axpro.refresh.monotonic_ns", return_value=999_000_000),
            patch.object(integration, "monotonic_ns", side_effect=[0, 999_000_000]),
        ):
            pending = asyncio.create_task(coord._async_update_data())
            await asyncio.wait_for(started.wait(), 3)
            if cancel:
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            else:
                deadline.reschedule(loop.time())
                with pytest.raises(integration.UpdateFailed):
                    await pending

        # Concurrent refresh while the abandoned worker still owns _worker_lock fails cleanly.
        if not cancel:
            with pytest.raises(integration.UpdateFailed):
                await coord._async_update_data()

        release.set()
        await asyncio.wait_for(finished.wait(), 3)

        after = coord.poll_statistics.snapshot()
        expected_failures = 0 if cancel else 2
        assert after["successes"] == 1
        assert after["failures"] == expected_failures
        assert after["avg_duration_ms"] == baseline["avg_duration_ms"]
        assert after["avg_read_ms"] == baseline["avg_read_ms"]
        assert after["poll_comparison"] == baseline["poll_comparison"]
        assert after["ac_sources"] == baseline["ac_sources"]

        # Subsequent accepted refresh averages ONLY the 2 accepted samples.
        with (
            patch("custom_components.hikvision_axpro.refresh.monotonic_ns", side_effect=[0, 15_000_000] * 5),
            patch.object(integration, "monotonic_ns", side_effect=[0, 60_000_000]),
        ):
            await coord._async_update_data()
        final = coord.poll_statistics.snapshot()
        assert final["successes"] == 2
        assert final["failures"] == expected_failures
        assert final["avg_duration_ms"] == 50.0
        assert final["avg_read_ms"] == dict.fromkeys(
            (section for section in READ_SECTIONS if section != "ac_power"), 10.0
        )
    finally:
        release.set()
        await hass.async_stop(force=True)


def test_entry_isolation_and_reset_on_reload(tmp_path):
    asyncio.run(_exercise_isolation_and_reload(tmp_path))


async def _exercise_isolation_and_reload(folder):
    hass, _, _ = await _load(folder)
    first_panel, second_panel = _StatsPanel(1), _StatsPanel(2)
    second_panel.use_custom_host = True
    second_panel.host_payload = {"AlarmHostStatus": {"HostStatus": {"faultNum": 0, "tamperEvident": False}}}
    second_panel.ac_status = 404
    second_panel.ac_payload = None
    first_entry, second_entry = _entry(first_panel, 1), _entry(second_panel, 2)
    clients = {first_panel.host: first_panel, second_panel.host: second_panel}
    for entry in (first_entry, second_entry):
        hass.config_entries._entries[entry.entry_id] = entry

    read_diag = diagnostics.async_get_config_entry_diagnostics

    try:
        with (
            patch.object(integration.hikaxpro, "HikAxPro", side_effect=lambda host, *a, **k: clients[host]),
            patch.object(hass.config_entries, "async_forward_entry_setups", new=AsyncMock(return_value=True)),
            patch.object(hass.config_entries, "async_unload_platforms", new=AsyncMock(return_value=True)),
        ):
            assert await integration.async_setup_entry(hass, first_entry)
            assert await integration.async_setup_entry(hass, second_entry)

            first_coord = hass.data[DOMAIN][first_entry.entry_id][DATA_COORDINATOR]
            second_coord = hass.data[DOMAIN][second_entry.entry_id][DATA_COORDINATOR]

            # Exercise entry 1 with extra successes and a failure; entry 2 stays at init only.
            await first_coord.async_refresh()
            first_panel.fail_error = ConnectionError("private-fail")
            await first_coord.async_refresh()
            first_panel.fail_error = None
            await first_coord.async_refresh()

            first_diag = await read_diag(hass, first_entry)
            second_diag = await read_diag(hass, second_entry)
            assert first_diag["poll_statistics"]["successes"] == 3
            assert first_diag["poll_statistics"]["failures"] == 1
            assert first_diag["ac_sources"] == {"direct": "skipped", "host": "valid"}
            assert second_diag["poll_statistics"]["successes"] == 1
            assert second_diag["poll_statistics"]["failures"] == 0
            assert second_diag["ac_sources"] == {"direct": "request_failed", "host": "missing"}

            # Unload entry 1, fail a setup retry, then reload entry 1.
            second_calls_before = second_panel.calls.copy()
            assert await integration.async_unload_entry(hass, first_entry)
            await first_entry._async_process_on_unload(hass)
            assert await read_diag(hass, first_entry) == {
                "schema_version": 2, "coordinator_present": False,
            }

            first_panel.fail_error = ConnectionError("private-setup-fail")
            with pytest.raises(ConfigEntryNotReady):
                await integration.async_setup_entry(hass, first_entry)
            await first_entry._async_process_on_unload(hass)
            first_panel.fail_error = None

            assert await integration.async_setup_entry(hass, first_entry)
            reloaded = await read_diag(hass, first_entry)
            assert reloaded["poll_statistics"]["successes"] == 1
            assert reloaded["poll_statistics"]["failures"] == 0
            assert reloaded["poll_statistics"]["poll_comparison"]["ac_power"] == {
                "match": 0, "different": 0, "unavailable": 0, "skipped": 1,
            }
            assert reloaded["poll_statistics"]["ac_sources"]["direct"] == {
                "valid": 0, "missing": 0, "invalid": 0, "request_failed": 0, "skipped": 1,
            }

            # Entry 2 remained completely isolated and made zero extra requests.
            assert second_panel.calls == second_calls_before
            assert (await read_diag(hass, second_entry))["poll_statistics"]["successes"] == 1
            assert (await read_diag(hass, second_entry))["poll_statistics"]["failures"] == 0

            assert await integration.async_unload_entry(hass, first_entry)
            await first_entry._async_process_on_unload(hass)
            assert await integration.async_unload_entry(hass, second_entry)
            await second_entry._async_process_on_unload(hass)
    finally:
        await hass.async_stop(force=True)


@pytest.mark.parametrize(
    ("ac_error", "expected_source", "expected_kind"),
    [
        (ValueError("secret-json-parse-error"), "request_failed", "response"),
        (integration.hikaxpro.errors.IncorrectResponseContentError(), "invalid", "response"),
        (TimeoutError("192.0.2.11 secret-timeout"), "request_failed", "timeout"),
        (integration.hikaxpro.errors.RequestTimeout(), "request_failed", "timeout"),
        (ConnectionError("192.0.2.11 secret-reset"), "request_failed", "transport"),
        (integration.hikaxpro.errors.Unreachable(), "request_failed", "transport"),
    ],
)
def test_direct_ac_distinguishes_invalid_responses_from_request_failure(
    tmp_path, ac_error, expected_source, expected_kind
):
    asyncio.run(_exercise_ac_error(tmp_path, ac_error, expected_source, expected_kind))


async def _exercise_ac_error(
    folder, ac_error: Exception, expected_source: str, expected_kind: str
):
    from custom_components.hikvision_axpro.host_entities import HikAcPowerBinary

    hass, _, _ = await _load(folder)
    panel = _StatsPanel(1)
    panel.use_custom_host = True
    panel.host_payload = {
        "AlarmHostStatus": {"HostStatus": {"faultNum": 0, "tamperEvident": False}}
    }
    panel.ac_error = ac_error
    coord = integration.HikAxProDataUpdateCoordinator(
        hass, panel, panel.mac, False, None, False, None, 30,
    )
    entry = SimpleNamespace(entry_id="private-entry-id", version=2)
    hass.data[DOMAIN] = {entry.entry_id: {DATA_COORDINATOR: coord}}
    try:
        await coord.async_refresh()
        assert coord.last_update_success is True
        entity = HikAcPowerBinary(coord, entry.entry_id)
        assert entity.available is False
        assert entity.is_on is None
        report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        blob = json.dumps(report)
        assert "secret" not in blob and panel.host not in blob and entry.entry_id not in blob
        assert report["ac_sources"] == {"direct": expected_source, "host": "missing"}
        assert report["poll_comparison"]["ac_power"] == "unavailable"
        assert report["poll_statistics"]["optional_errors"] == {
            "ac_power": {expected_kind: 1},
        }
        assert report["poll_statistics"]["ac_sources"]["direct"] == {
            "valid": 0,
            "missing": 0,
            "invalid": int(expected_source == "invalid"),
            "request_failed": int(expected_source == "request_failed"),
            "skipped": 0,
        }
        assert report["poll_statistics"]["ac_sources"]["host"] == {
            "valid": 0, "missing": 1, "invalid": 0, "request_failed": 0, "skipped": 0,
        }
    finally:
        await hass.async_stop(force=True)
