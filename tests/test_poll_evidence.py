"""Synthetic offline tests for poll freshness evidence and host-reuse evaluation."""

from __future__ import annotations

from copy import deepcopy
import json
import logging
from typing import Any

import pytest

from custom_components.hikvision_axpro.poll_comparison import (
    COMPARISON_BOTH_EMPTY,
    COMPARISON_DIFFERENT,
    COMPARISON_MATCH,
    COMPARISON_SKIPPED,
    COMPARISON_UNAVAILABLE,
    compare_poll_sources,
)
from custom_components.hikvision_axpro.poll_evidence import (
    EVIDENCE_SECTIONS,
    SOURCE_CHOICES,
    SOURCE_DIRECT,
    SOURCE_HOST,
    can_reuse_host_hub_batteries,
    can_reuse_host_peripherals,
    evaluate_host_reuse,
    matched_change_fields,
    matched_changes,
)

NAN = float("nan")
INF = float("inf")


def _host(
    *,
    batteries: Any = None,
    ex_dev: Any = None,
    ac_connect: Any = True,
) -> dict[str, Any]:
    """Build a synthetic raw stored host response."""
    alarm: dict[str, Any] = {"HostStatus": {"ACConnect": ac_connect}}
    if batteries is not None:
        alarm["BatteryList"] = batteries
    if ex_dev is not None:
        alarm["ExDevStatus"] = ex_dev
    return {"AlarmHostStatus": alarm}


def _sample_batteries() -> list[dict[str, Any]]:
    return [
        {
            "Battery": {
                "id": 0,
                "percent": 100,
                "status": "normal",
                "voltage": 12.6,
                "name": "private-battery-name",
            }
        }
    ]


def _sample_ex_dev() -> dict[str, Any]:
    return {
        "OutputList": [
            {
                "Output": {
                    "id": 0,
                    "name": "private-relay",
                    "status": "off",
                    "version": "V1.0.0",
                }
            }
        ],
        "SirenList": [
            {
                "Siren": {
                    "id": 1,
                    "name": "private-siren",
                    "status": "off",
                    "tamperEvident": False,
                    "isViaRepeater": False,
                    "abnormalOrNot": False,
                    "mainPowerSupply": True,
                    "charge": "normal",
                    "chargeValue": 100,
                    "temperature": 20,
                    "signal": -60,
                }
            }
        ],
        "KeypadList": [
            {
                "Keypad": {
                    "id": 1,
                    "name": "private-keypad",
                    "status": "online",
                    "tamperEvident": False,
                    "isViaRepeater": False,
                    "charge": "normal",
                    "chargeValue": 90,
                    "temperature": 21,
                    "signal": -55,
                    "mainPowerSupply": True,
                }
            }
        ],
        "RepeaterList": [
            {
                "Repeater": {
                    "id": 1,
                    "name": "private-repeater",
                    "status": "online",
                    "tamperEvident": False,
                    "mainPowerSupply": True,
                    "charge": "normal",
                    "chargeValue": 85,
                    "temperature": 22,
                    "signal": -50,
                }
            }
        ],
        "ExtensionList": [
            {
                "ExtensionModule": {
                    "id": 1,
                    "name": "private-ext",
                    "status": "online",
                    "tamperEvident": False,
                    "charge": "normal",
                    "type": "wired",
                }
            }
        ],
        "RemoteList": [
            {
                "Remote": {
                    "id": 0,
                    "name": "private-remote",
                    "userNickName": "private-user",
                    "charge": "normal",
                    "version": "V1.0.0",
                }
            }
        ],
        "CardReaderList": [],
        "TransmitterList": [],
        "OutputModList": [],
    }


def _match_all() -> dict[str, str]:
    return {
        "ac_power": COMPARISON_UNAVAILABLE,
        "peripherals": COMPARISON_MATCH,
        "hub_batteries": COMPARISON_MATCH,
    }


def _paired_comparison(host: dict[str, Any]) -> dict[str, str]:
    """Compute a real compare_poll_sources result where host and direct agree."""
    alarm = host["AlarmHostStatus"]
    return compare_poll_sources(
        host,
        {"ExDevStatus": deepcopy(alarm["ExDevStatus"])},
        {"BatteryList": deepcopy(alarm["BatteryList"])},
        None,
        ac_skipped=True,
    )


def test_matched_changes_unchanged_returns_empty():
    prev = _host(batteries=_sample_batteries(), ex_dev=_sample_ex_dev())
    curr = deepcopy(prev)
    comp = _paired_comparison(prev)
    assert comp["peripherals"] == COMPARISON_MATCH
    assert comp["hub_batteries"] == COMPARISON_MATCH
    assert matched_changes(prev, comp, curr, comp) == set()


def test_matched_changes_both_sections_and_independent_gating():
    prev = _host(batteries=_sample_batteries(), ex_dev=_sample_ex_dev())
    curr = deepcopy(prev)
    curr["AlarmHostStatus"]["BatteryList"][0]["Battery"]["percent"] = 95
    curr["AlarmHostStatus"]["ExDevStatus"]["OutputList"][0]["Output"]["status"] = "on"

    prev_comp = _paired_comparison(prev)
    curr_comp = _paired_comparison(curr)
    assert matched_changes(prev, prev_comp, curr, curr_comp) == {
        "peripherals",
        "hub_batteries",
    }

    assert matched_change_fields(prev, prev_comp, curr, curr_comp) == {
        "peripherals": {"Output.status"}, "hub_batteries": {"percent"},
    }
    # Each section is gated independently by both comparison labels.
    for non_match in (
        COMPARISON_DIFFERENT,
        COMPARISON_BOTH_EMPTY,
        COMPARISON_UNAVAILABLE,
        COMPARISON_SKIPPED,
        None,
    ):
        prev_bad_periph = {**prev_comp, "peripherals": non_match}
        curr_bad_periph = {**curr_comp, "peripherals": non_match}
        assert matched_changes(prev, prev_bad_periph, curr, curr_comp) == {"hub_batteries"}
        assert matched_changes(prev, prev_comp, curr, curr_bad_periph) == {"hub_batteries"}

        prev_bad_batt = {**prev_comp, "hub_batteries": non_match}
        curr_bad_batt = {**curr_comp, "hub_batteries": non_match}
        assert matched_changes(prev, prev_bad_batt, curr, curr_comp) == {"peripherals"}
        assert matched_changes(prev, prev_comp, curr, curr_bad_batt) == {"peripherals"}

    # Missing or non-mapping comparison dicts yield no confirmed changes.
    assert matched_changes(prev, None, curr, curr_comp) == set()
    assert matched_changes(prev, prev_comp, curr, None) == set()
    assert matched_changes(prev, {}, curr, {}) == set()


@pytest.mark.parametrize(
    ("field", "before", "after"),
    [
        ("percent", 100, 99),
        ("percent", 0, 1),
        ("percent", 1, 0),
        ("voltage", 12.6, 12.4),
        ("voltage", 0, 12.0),
        ("status", "normal", "charging"),
    ],
)
def test_matched_changes_hub_battery_readings(field, before, after):
    prev = _host(batteries=_sample_batteries(), ex_dev=_sample_ex_dev())
    curr = deepcopy(prev)
    prev["AlarmHostStatus"]["BatteryList"][0]["Battery"][field] = before
    curr["AlarmHostStatus"]["BatteryList"][0]["Battery"][field] = after
    assert matched_changes(
        prev, _paired_comparison(prev), curr, _paired_comparison(curr)
    ) == {"hub_batteries"}


@pytest.mark.parametrize(
    ("list_key", "node_key", "field", "before", "after"),
    [
        ("OutputList", "Output", "status", "off", "on"),
        ("OutputList", "Output", "status", "on", "off"),
        ("RemoteList", "Remote", "charge", "normal", "lowPower"),
        ("RemoteList", "Remote", "charge", "lowPower", "normal"),
        ("RepeaterList", "Repeater", "status", "online", "offline"),
        ("RepeaterList", "Repeater", "signal", 0, -65),
        ("RepeaterList", "Repeater", "temperature", 0, -5),
        ("RepeaterList", "Repeater", "charge", "normal", "lowPower"),
        ("RepeaterList", "Repeater", "chargeValue", 0, 10),
        ("RepeaterList", "Repeater", "tamperEvident", False, True),
        ("RepeaterList", "Repeater", "mainPowerSupply", True, False),
        ("SirenList", "Siren", "status", "off", "on"),
        ("SirenList", "Siren", "tamperEvident", False, True),
        ("SirenList", "Siren", "isViaRepeater", False, True),
        ("SirenList", "Siren", "abnormalOrNot", False, True),
        ("SirenList", "Siren", "mainPowerSupply", True, False),
        ("SirenList", "Siren", "charge", "normal", "lowPower"),
        ("SirenList", "Siren", "chargeValue", 100, 80),
        ("SirenList", "Siren", "temperature", 20, 25),
        ("SirenList", "Siren", "signal", -60, -70),
        ("KeypadList", "Keypad", "status", "online", "offline"),
        ("KeypadList", "Keypad", "tamperEvident", False, True),
        ("KeypadList", "Keypad", "isViaRepeater", False, True),
        ("KeypadList", "Keypad", "charge", "normal", "lowPower"),
        ("KeypadList", "Keypad", "chargeValue", 90, 85),
        ("KeypadList", "Keypad", "temperature", 21, 19),
        ("KeypadList", "Keypad", "signal", -55, -62),
        ("ExtensionList", "ExtensionModule", "status", "online", "offline"),
        ("ExtensionList", "ExtensionModule", "tamperEvident", False, True),
        ("ExtensionList", "ExtensionModule", "charge", "normal", "lowPower"),
    ],
)
def test_matched_changes_peripheral_readings(list_key, node_key, field, before, after):
    prev = _host(batteries=_sample_batteries(), ex_dev=_sample_ex_dev())
    curr = deepcopy(prev)
    prev["AlarmHostStatus"]["ExDevStatus"][list_key][0][node_key][field] = before
    curr["AlarmHostStatus"]["ExDevStatus"][list_key][0][node_key][field] = after
    assert matched_changes(
        prev, _paired_comparison(prev), curr, _paired_comparison(curr)
    ) == {"peripherals"}


def test_matched_changes_ignores_order_id_churn_metadata_and_non_entity_fields():
    prev = _host(
        batteries=[
            {"Battery": {"id": 0, "percent": 100, "voltage": 12, "name": "B0"}},
            {"Battery": {"id": 1, "percent": 80, "voltage": 12.0, "name": "B1"}},
        ],
        ex_dev={
            "OutputList": [
                {"Output": {"id": 0, "status": "on", "name": "R0", "version": "V1"}},
                {"Output": {"id": 1, "status": "off", "name": "R1", "moduleChannel": 1}},
            ],
            "RemoteList": [
                {"Remote": {"id": 0, "charge": "normal", "userNickName": "private-a"}},
                {"Remote": {"id": 2, "charge": "lowPower", "seq": "SEQ-1"}},
            ],
            "KeypadList": [
                {"Keypad": {"id": 1, "status": "online", "mainPowerSupply": True}},
            ],
            "ExtensionList": [
                {"ExtensionModule": {"id": 1, "status": "online", "type": "wired"}},
            ],
            "CardReaderList": [
                {"CardReader": {"id": 1, "status": "online", "signal": -40}},
            ],
            "OutputModList": [
                {"OutputMod": {"id": 1, "status": "online", "temperature": 25}},
            ],
            "TransmitterList": [
                {"Transmitter": {"id": 1, "status": "online", "signal": -50}},
            ],
        },
    )
    curr = _host(
        batteries=[
            # Reordered, int/float equivalent, metadata changed, new battery added.
            {"Battery": {"id": 1, "percent": 80.0, "voltage": 12, "name": "Renamed-1"}},
            {"Battery": {"id": 0, "percent": 100, "voltage": 12.0, "name": "Renamed-0"}},
            {"Battery": {"id": 2, "percent": 50, "voltage": 11.5}},
        ],
        ex_dev={
            # Reordered, case-equivalent relay status, metadata changed, unmapped kinds changed.
            "OutputList": [
                {"Output": {"id": 1, "status": "OFF", "name": "New-R1", "moduleChannel": 2}},
                {"Output": {"id": 0, "status": "ON", "name": "New-R0", "version": "V2"}},
                {"Output": {"id": 9, "status": "on"}},
            ],
            "RemoteList": [
                {"Remote": {"id": 2, "charge": "lowPower", "seq": "SEQ-2"}},
                {"Remote": {"id": 0, "charge": "normal", "userNickName": "private-b"}},
            ],
            "KeypadList": [
                # mainPowerSupply is not used by Keypad entities.
                {"Keypad": {"id": 1, "status": "online", "mainPowerSupply": False}},
            ],
            "ExtensionList": [
                # type is static hardware metadata, not a live reading.
                {"ExtensionModule": {"id": 1, "status": "online", "type": "wireless"}},
            ],
            "CardReaderList": [
                {"CardReader": {"id": 1, "status": "offline", "signal": -90}},
            ],
            "OutputModList": [
                {"OutputMod": {"id": 1, "status": "offline", "temperature": 40}},
            ],
            "TransmitterList": [
                {"Transmitter": {"id": 1, "status": "offline", "signal": -90}},
            ],
            "metadataTimestamp": 123456,
        },
    )
    assert matched_changes(prev, _match_all(), curr, _match_all()) == set()

    # Reordered WITH a real reading change on battery id 0 and remote id 2 still registers.
    curr["AlarmHostStatus"]["BatteryList"][1]["Battery"]["percent"] = 90
    curr["AlarmHostStatus"]["ExDevStatus"]["RemoteList"][0]["Remote"]["charge"] = "normal"
    assert matched_changes(prev, _match_all(), curr, _match_all()) == {
        "hub_batteries",
        "peripherals",
    }


def test_matched_changes_ignores_id_swap_removal_and_cross_kind_same_id():
    prev = _host(
        batteries=[{"Battery": {"id": 0, "percent": 100}}],
        ex_dev={"OutputList": [{"Output": {"id": 1, "status": "off"}}]},
    )
    curr = _host(
        batteries=[{"Battery": {"id": 1, "percent": 50}}],
        ex_dev={"SirenList": [{"Siren": {"id": 1, "status": "on"}}]},
    )
    assert matched_changes(prev, _match_all(), curr, _match_all()) == set()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (False, 50),
        (50, False),
        (True, 100),
        (-1, 50),
        (101, 50),
        (NAN, 50),
        (INF, 50),
        (NAN, NAN),
        (None, 50),
        (50, None),
        ("80", 50),
    ],
)
def test_matched_changes_rejects_invalid_and_missing_transitions(before, after):
    prev = _host(
        batteries=[{"Battery": {"id": 0, "percent": before}}],
        ex_dev={"OutputList": [{"Output": {"id": 0, "status": "on"}}]},
    )
    curr = _host(
        batteries=[{"Battery": {"id": 0, "percent": after}}],
        ex_dev={"OutputList": [{"Output": {"id": 0, "status": "on"}}]},
    )
    assert matched_changes(prev, _match_all(), curr, _match_all()) == set()


def test_matched_changes_rejects_malformed_and_invalid_peripheral_values():
    prev = _host(
        batteries=_sample_batteries(),
        ex_dev={
            "OutputList": [{"Output": {"id": 0, "status": "notRelated"}}],
            "RemoteList": [{"Remote": {"id": 0, "charge": "unknownA"}}],
            "RepeaterList": [
                {
                    "Repeater": {
                        "id": 1,
                        "status": "   ",
                        "tamperEvident": 0,
                        "signal": False,
                    }
                }
            ],
        },
    )
    curr = _host(
        batteries=_sample_batteries(),
        ex_dev={
            "OutputList": [{"Output": {"id": 0, "status": "on"}}],
            "RemoteList": [{"Remote": {"id": 0, "charge": "Normal"}}],
            "RepeaterList": [
                {
                    "Repeater": {
                        "id": 1,
                        "status": "online",
                        "tamperEvident": True,
                        "signal": -55,
                    }
                }
            ],
        },
    )
    assert matched_changes(prev, _match_all(), curr, _match_all()) == set()


@pytest.mark.parametrize(
    "bad_host",
    [
        None,
        "bad",
        [],
        {},
        {"HostStatus": {"ACConnect": True}},
        {"AlarmHostStatus": None},
        {"AlarmHostStatus": {}},
        {"AlarmHostStatus": {"BatteryList": [], "ExDevStatus": {}}},
        {"AlarmHostStatus": {"BatteryList": "bad", "ExDevStatus": "bad"}},
        {
            "AlarmHostStatus": {
                "BatteryList": [{"Battery": {"id": 0, "percent": 50}}] * 2,
                "ExDevStatus": {
                    "OutputList": [{"Output": {"id": 0, "status": "on"}}] * 2
                },
            }
        },
        {
            "AlarmHostStatus": {
                "BatteryList": [{"Battery": {"id": False, "percent": 50}}],
                "ExDevStatus": {
                    "OutputList": [{"Output": {"id": -1, "status": "on"}}]
                },
            }
        },
        {
            "AlarmHostStatus": {
                "BatteryList": [None],
                "ExDevStatus": {
                    "OutputList": [{"Output": {"id": 0, "status": "on"}}],
                    "SirenList": "malformed",
                },
            }
        },
    ],
)
def test_matched_changes_handles_malformed_host_defensively(bad_host):
    valid = _host(batteries=_sample_batteries(), ex_dev=_sample_ex_dev())
    assert matched_changes(bad_host, _match_all(), valid, _match_all()) == set()
    assert matched_changes(valid, _match_all(), bad_host, _match_all()) == set()


def test_evaluate_host_reuse_happy_paths_and_realistic_model_shapes():
    # Panel A (M-WE): RemoteList populated, others empty, ExtensionList omitted.
    panel_a = _host(
        batteries=[{"Battery": {"id": 0, "percent": 0, "status": "normal", "voltage": 0}}],
        ex_dev={
            "RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}],
            "OutputList": [],
            "SirenList": [],
            "KeypadList": [],
            "CardReaderList": [],
            "TransmitterList": [],
            "OutputModList": [],
        },
    )
    assert evaluate_host_reuse(panel_a) == {
        "peripherals": SOURCE_HOST,
        "hub_batteries": SOURCE_HOST,
    }

    # Panel B (M2H-WE): RemoteList, RepeaterList, OutputList populated, ExtensionList omitted.
    panel_b = _host(
        batteries=_sample_batteries(),
        ex_dev={
            "RemoteList": [{"Remote": {"id": 0, "charge": "lowPower"}}],
            "RepeaterList": [
                {
                    "Repeater": {
                        "id": 0,
                        "status": "online",
                        "tamperEvident": False,
                        "mainPowerSupply": False,
                        "signal": 0,
                        "temperature": 0,
                        "chargeValue": 0,
                    }
                }
            ],
            "OutputList": [{"Output": {"id": 0, "status": "off"}}],
            "SirenList": [],
            "KeypadList": [],
        },
    )
    assert evaluate_host_reuse(
        panel_b,
        previous_host=deepcopy(panel_b),
        expected_peripheral_lists=("RemoteList", "RepeaterList", "OutputList"),
        prior_peripherals={"Remote": {0}, "Repeater": {0}, "Output": {0}, "Siren": set()},
        prior_batteries={0},
    ) == {
        "peripherals": SOURCE_HOST,
        "hub_batteries": SOURCE_HOST,
    }


def test_evaluate_host_reuse_independent_section_fallback():
    base = _host(batteries=_sample_batteries(), ex_dev=_sample_ex_dev())

    # Break only hub_batteries -> peripherals stays host, hub_batteries falls back to direct.
    bad_batt = deepcopy(base)
    bad_batt["AlarmHostStatus"]["BatteryList"] = []
    assert evaluate_host_reuse(bad_batt) == {
        "peripherals": SOURCE_HOST,
        "hub_batteries": SOURCE_DIRECT,
    }

    # Break only peripherals -> hub_batteries stays host, peripherals falls back to direct.
    bad_periph = deepcopy(base)
    bad_periph["AlarmHostStatus"]["ExDevStatus"] = {}
    assert evaluate_host_reuse(bad_periph) == {
        "peripherals": SOURCE_DIRECT,
        "hub_batteries": SOURCE_HOST,
    }


@pytest.mark.parametrize(
    "bad_ex_dev",
    [
        None,
        [],
        {},
        {"OutputList": [], "RemoteList": []},
        {"CardReaderList": [{"CardReader": {"id": 1, "status": "online"}}]},
        {"OutputList": None, "RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}]},
        {"OutputList": "bad", "RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}]},
        {
            "RemoteList": [
                {"Remote": {"id": 0, "charge": "normal"}},
                {"Remote": {"id": 0, "charge": "normal"}},
            ]
        },
        {
            "RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}],
            "CardReaderList": [{"CardReader": {"id": 1}}, {"CardReader": {"id": 1}}],
        },
        {"RemoteList": [{"Remote": {"id": False, "charge": "normal"}}]},
        {"RemoteList": [{"Remote": {"id": -1, "charge": "normal"}}]},
        {"RemoteList": [None, {"Remote": {"id": 0, "charge": "normal"}}]},
        {"RemoteList": [{"Remote": {"id": 0, "charge": "unknown"}}]},
        {"RemoteList": [{"Remote": {"id": 0, "charge": "Normal"}}]},
        {"RemoteList": [{"Remote": {"id": 0}}]},
        {"OutputList": [{"Output": {"id": 0, "status": "notRelated"}}]},
        {"OutputList": [{"Output": {"id": 0, "status": True}}]},
        {"OutputList": [{"Output": {"id": 0}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "status": ""}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "status": "online", "signal": False}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "status": "online", "signal": -65.5}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "status": "online", "temperature": 21.5}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "status": "online", "chargeValue": 101}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "status": "online", "chargeValue": 50.5}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "status": "online", "tamperEvident": 0}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "status": "online", "mainPowerSupply": "true"}}]},
        {"RepeaterList": [{"Repeater": {"id": 1, "name": "NoReadings"}}]},
        {"SirenList": [{"Siren": {"id": 1, "status": "off", "abnormalOrNot": "false"}}]},
        {"KeypadList": [{"Keypad": {"id": 1, "status": "online", "isViaRepeater": 1}}]},
        {"ExtensionList": [{"ExtensionModule": {"id": 1, "status": "   "}}]},
    ],
)
def test_evaluate_host_reuse_rejects_bad_peripherals(bad_ex_dev):
    host = _host(batteries=_sample_batteries(), ex_dev=bad_ex_dev)
    result = evaluate_host_reuse(host)
    assert result == {
        "peripherals": SOURCE_DIRECT,
        "hub_batteries": SOURCE_HOST,
    }


@pytest.mark.parametrize(
    "bad_batteries",
    [
        None,
        "bad",
        [],
        [None],
        [{}],
        [{"Battery": "bad"}],
        [{"Battery": {"id": False, "percent": 50}}],
        [{"Battery": {"id": -1, "percent": 50}}],
        [{"Battery": {"id": 0, "percent": 50}}, {"Battery": {"id": 0, "percent": 60}}],
        [{"Battery": {"id": 0, "percent": False}}],
        [{"Battery": {"id": 0, "percent": -1}}],
        [{"Battery": {"id": 0, "percent": 101}}],
        [{"Battery": {"id": 0, "percent": NAN}}],
        [{"Battery": {"id": 0, "percent": INF}}],
        [{"Battery": {"id": 0, "percent": "80"}}],
        [{"Battery": {"id": 0, "percent": 80, "voltage": False}}],
        [{"Battery": {"id": 0, "percent": 80, "voltage": NAN}}],
        [{"Battery": {"id": 0, "percent": 80, "status": "   "}}],
        [{"Battery": {"id": 0, "name": "NoReadings"}}],
    ],
)
def test_evaluate_host_reuse_rejects_bad_batteries(bad_batteries):
    host = _host(batteries=bad_batteries, ex_dev=_sample_ex_dev())
    result = evaluate_host_reuse(host)
    assert result == {
        "peripherals": SOURCE_HOST,
        "hub_batteries": SOURCE_DIRECT,
    }


def test_evaluate_host_reuse_detects_partial_lists_and_prior_inventory_loss():
    prev = _host(
        batteries=[
            {"Battery": {"id": 0, "percent": 100, "voltage": 12.6}},
            {"Battery": {"id": 1, "percent": 90, "voltage": 12.4}},
        ],
        ex_dev={
            "OutputList": [{"Output": {"id": 0, "status": "off"}}],
            "RemoteList": [
                {"Remote": {"id": 0, "charge": "normal"}},
                {"Remote": {"id": 1, "charge": "normal"}},
            ],
            "RepeaterList": [
                {"Repeater": {"id": 1, "status": "online", "signal": -55}}
            ],
            "SirenList": [],
        },
    )

    # Dropping one battery ID forces direct fallback only for hub_batteries.
    lost_battery = deepcopy(prev)
    lost_battery["AlarmHostStatus"]["BatteryList"].pop()
    assert evaluate_host_reuse(lost_battery, previous_host=prev) == {
        "peripherals": SOURCE_HOST,
        "hub_batteries": SOURCE_DIRECT,
    }
    assert evaluate_host_reuse(lost_battery, prior_batteries={0, 1}) == {
        "peripherals": SOURCE_HOST,
        "hub_batteries": SOURCE_DIRECT,
    }

    # Dropping a previously valid battery field forces direct fallback for hub_batteries.
    lost_batt_field = deepcopy(prev)
    del lost_batt_field["AlarmHostStatus"]["BatteryList"][0]["Battery"]["voltage"]
    assert evaluate_host_reuse(lost_batt_field, previous_host=prev) == {
        "peripherals": SOURCE_HOST,
        "hub_batteries": SOURCE_DIRECT,
    }

    # Dropping one peripheral ID forces direct fallback only for peripherals.
    lost_remote = deepcopy(prev)
    lost_remote["AlarmHostStatus"]["ExDevStatus"]["RemoteList"].pop()
    assert evaluate_host_reuse(lost_remote, previous_host=prev) == {
        "peripherals": SOURCE_DIRECT,
        "hub_batteries": SOURCE_HOST,
    }
    assert evaluate_host_reuse(
        lost_remote, prior_peripherals={"Remote": {0, 1}}
    ) == {
        "peripherals": SOURCE_DIRECT,
        "hub_batteries": SOURCE_HOST,
    }

    # Omitting an empty list key that existed previously (partial ExDevStatus) forces direct.
    omitted_empty_list = deepcopy(prev)
    del omitted_empty_list["AlarmHostStatus"]["ExDevStatus"]["SirenList"]
    assert evaluate_host_reuse(omitted_empty_list, previous_host=prev) == {
        "peripherals": SOURCE_DIRECT,
        "hub_batteries": SOURCE_HOST,
    }
    assert evaluate_host_reuse(
        omitted_empty_list, expected_peripheral_lists={"SirenList", "RemoteList"}
    ) == {
        "peripherals": SOURCE_DIRECT,
        "hub_batteries": SOURCE_HOST,
    }

    # Dropping a previously valid peripheral reading field forces direct.
    lost_signal = deepcopy(prev)
    del lost_signal["AlarmHostStatus"]["ExDevStatus"]["RepeaterList"][0]["Repeater"]["signal"]
    assert evaluate_host_reuse(lost_signal, previous_host=prev) == {
        "peripherals": SOURCE_DIRECT,
        "hub_batteries": SOURCE_HOST,
    }

    # Adding a brand new device while keeping all prior devices still allows host reuse.
    added = deepcopy(prev)
    added["AlarmHostStatus"]["BatteryList"].append(
        {"Battery": {"id": 2, "percent": 75, "voltage": 12.1}}
    )
    added["AlarmHostStatus"]["ExDevStatus"]["RemoteList"].append(
        {"Remote": {"id": 2, "charge": "lowPower"}}
    )
    assert evaluate_host_reuse(added, previous_host=prev) == {
        "peripherals": SOURCE_HOST,
        "hub_batteries": SOURCE_HOST,
    }


def test_evaluate_host_reuse_fails_closed_on_invalid_prior_arguments():
    host = _host(batteries=_sample_batteries(), ex_dev=_sample_ex_dev())
    assert can_reuse_host_hub_batteries(host, prior_ids=[False]) is False
    assert can_reuse_host_hub_batteries(host, prior_ids="0") is False  # type: ignore[arg-type]
    assert can_reuse_host_peripherals(host, expected_lists=["UnknownList"]) is False
    assert can_reuse_host_peripherals(host, expected_lists="RemoteList") is False  # type: ignore[arg-type]
    assert can_reuse_host_peripherals(host, prior_devices={"Unknown": {0}}) is False
    assert can_reuse_host_peripherals(host, prior_devices={"Remote": [False]}) is False
    assert can_reuse_host_peripherals(host, prior_devices={"Remote": "0"}) is False  # type: ignore[arg-type]
    assert evaluate_host_reuse(None) == {
        "peripherals": SOURCE_DIRECT,
        "hub_batteries": SOURCE_DIRECT,
    }


def test_poll_evidence_is_pure_anonymous_and_silent(caplog):
    prev = _host(batteries=_sample_batteries(), ex_dev=_sample_ex_dev())
    curr = deepcopy(prev)
    curr["AlarmHostStatus"]["BatteryList"][0]["Battery"]["percent"] = 90
    curr["AlarmHostStatus"]["ExDevStatus"]["RemoteList"][0]["Remote"]["charge"] = "lowPower"
    prev_snapshot = deepcopy(prev)
    curr_snapshot = deepcopy(curr)
    comp = _match_all()
    comp_snapshot = deepcopy(comp)

    with caplog.at_level(logging.DEBUG):
        changed = matched_changes(prev, comp, curr, comp)
        reuse_ok = evaluate_host_reuse(curr, previous_host=prev)
        reuse_bad = evaluate_host_reuse({"AlarmHostStatus": {"BatteryList": "bad"}})

    assert caplog.records == []
    assert prev == prev_snapshot
    assert curr == curr_snapshot
    assert comp == comp_snapshot
    assert changed <= set(EVIDENCE_SECTIONS)
    assert set(reuse_ok) == set(EVIDENCE_SECTIONS)
    assert set(reuse_ok.values()) <= set(SOURCE_CHOICES)
    assert set(reuse_bad.values()) == {SOURCE_DIRECT}
    serialized = json.dumps({"changed": sorted(changed), "reuse": reuse_ok})
    assert "private" not in serialized


def test_unusable_previous_section_cannot_establish_inventory_continuity():
    host = _host(
        batteries=[{"Battery": {"id": 0, "percent": 50}}],
        ex_dev={"RemoteList": [{"Remote": {"id": 0, "charge": "normal"}}]},
    )
    previous = deepcopy(host)
    previous["AlarmHostStatus"]["BatteryList"] *= 2
    assert evaluate_host_reuse(host, previous_host=previous) == {
        "peripherals": SOURCE_HOST, "hub_batteries": SOURCE_DIRECT,
    }
    previous = deepcopy(host)
    previous["AlarmHostStatus"]["ExDevStatus"]["RemoteList"] *= 2
    assert evaluate_host_reuse(host, previous_host=previous) == {
        "peripherals": SOURCE_DIRECT, "hub_batteries": SOURCE_HOST,
    }
    assert not can_reuse_host_peripherals(host, expected_lists=[[]])


@pytest.mark.parametrize("section", [
    {"OutputList": [{"Output": {"id": 0, "status": "off", "tamperEvident": "false"}}]},
    {"RepeaterList": [{"Repeater": {"id": 0, "status": "online", "name": []}}]},
    {"RemoteList": [{"Remote": {"id": 0, "charge": "normal", "seq": ["private"]}}]},
])
def test_peripheral_reuse_requires_the_full_wire_model(section, caplog):
    host = _host(batteries=_sample_batteries(), ex_dev=section)
    assert evaluate_host_reuse(host) == {
        "peripherals": SOURCE_DIRECT, "hub_batteries": SOURCE_HOST,
    }
    assert not caplog.records
