"""Synthetic offline unit tests for bounded CID metadata decoding."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
import xml.etree.ElementTree as ET

import pytest

from custom_components.hikvision_axpro import cid_details, stream_parser, stream_probe
from custom_components.hikvision_axpro.cid_details import (
    ARM_DISARM_CODE_MAP,
    CID_ARMING_MODES,
    CID_DIRECTIONS,
    CIDDetails,
    EMPTY_CID_DETAILS,
    decode_cid_fields,
    decode_xml_cid_details,
    parse_cid_code,
    parse_cid_uint16,
)


def test_cid_details_dataclass_contract_exports_and_no_logging() -> None:
    assert stream_parser.CIDDetails is CIDDetails
    assert stream_probe.CIDDetails is CIDDetails
    assert "logging" not in vars(cid_details)

    default = CIDDetails()
    assert default == EMPTY_CID_DETAILS
    assert default.zone_id is None
    assert default.area_id is None
    assert default.direction is None
    assert default.arming_mode is None
    assert not hasattr(default, "__dict__")
    assert hasattr(CIDDetails, "__slots__")

    with pytest.raises(FrozenInstanceError):
        default.zone_id = 1  # type: ignore[misc]

    assert CID_DIRECTIONS == ("arm", "disarm")
    assert CID_ARMING_MODES == ("away", "stay", "automatic")
    assert ARM_DISARM_CODE_MAP == {
        1401: ("disarm", None),
        3401: ("arm", "away"),
        3441: ("arm", "stay"),
        1403: ("disarm", "automatic"),
        3403: ("arm", "automatic"),
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (0, 0),
        (1, 1),
        (65535, 65535),
        ("0", 0),
        ("00", 0),
        ("000", 0),
        ("00000000", 0),
        ("01", 1),
        ("001", 1),
        ("00001", 1),
        ("65535", 65535),
        ("00065535", 65535),
    ],
)
def test_parse_cid_uint16_valid(raw: object, expected: int) -> None:
    parsed = parse_cid_uint16(raw)
    assert type(parsed) is int
    assert parsed == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        True,
        False,
        -1,
        65536,
        10**20,
        0.0,
        1.0,
        float("nan"),
        float("inf"),
        "",
        " ",
        " 1",
        "1 ",
        "1\n",
        "+1",
        "-1",
        "-0",
        "1.0",
        "1_0",
        "0x1",
        "65536",
        "00065536",
        "000000001",
        "0" * 40 + "1",
        "١",
        "②",
        "zone1",
        [],
        {},
    ],
)
def test_parse_cid_uint16_rejected(raw: object) -> None:
    assert parse_cid_uint16(raw) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (1401, 1401),
        ("1401", 1401),
        (3401, 3401),
        ("3401", 3401),
        (3441, 3441),
        ("3441", 3441),
        (1403, 1403),
        ("1403", 1403),
        (3403, 3403),
        ("3403", 3403),
        (1103, 1103),
        ("0000", 0),
    ],
)
def test_parse_cid_code_valid(raw: object, expected: int) -> None:
    parsed = parse_cid_code(raw)
    assert type(parsed) is int
    assert parsed == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        True,
        False,
        0,
        401,
        999,
        10000,
        -1401,
        1401.0,
        "",
        "340",
        "03401",
        " 3401",
        "3401 ",
        "3401\n",
        "+3401",
        "-3401",
        "34_01",
        "٣٤٠١",
        "arm",
        [],
        {},
    ],
)
def test_parse_cid_code_rejected(raw: object) -> None:
    assert parse_cid_code(raw) is None


@pytest.mark.parametrize(
    ("code", "expected_direction", "expected_mode"),
    [
        (1401, "disarm", None),
        ("1401", "disarm", None),
        (3401, "arm", "away"),
        ("3401", "arm", "away"),
        (3441, "arm", "stay"),
        ("3441", "arm", "stay"),
        (1403, "disarm", "automatic"),
        ("1403", "disarm", "automatic"),
        (3403, "arm", "automatic"),
        ("3403", "arm", "automatic"),
    ],
)
def test_appendix_g_arm_disarm_mappings_code_standard_and_agreement(
    code: int | str,
    expected_direction: str,
    expected_mode: str | None,
) -> None:
    expected = CIDDetails(
        zone_id=None,
        area_id=1,
        direction=expected_direction,
        arming_mode=expected_mode,
    )
    # Via 'code' only
    assert (
        decode_cid_fields(
            "armAndDisarm",
            {"code": code, "system": 1, "zone": 5},
        )
        == expected
    )
    # Via 'standardCIDcode' only
    assert (
        decode_cid_fields(
            "armAndDisarm",
            {"standardCIDcode": code, "system": "01", "zone": 5},
        )
        == expected
    )
    # Both present and agreeing (int + str mixed)
    other = str(code) if isinstance(code, int) else int(code)
    assert (
        decode_cid_fields(
            "armAndDisarm",
            {"code": code, "standardCIDcode": other, "system": 1},
        )
        == expected
    )


@pytest.mark.parametrize(
    "cid_obj",
    [
        # Unknown 4-digit codes
        {"code": 1103, "system": 2},
        {"standardCIDcode": "1400", "system": 2},
        {"code": 3400, "standardCIDcode": 3400, "system": 2},
        {"code": 1407, "system": 2},
        # Conflicts between code and standardCIDcode
        {"code": 3401, "standardCIDcode": 1401, "system": 2},
        {"code": 3401, "standardCIDcode": 3441, "system": 2},
        {"code": 3401, "standardCIDcode": 1103, "system": 2},
        {"code": 1103, "standardCIDcode": 3401, "system": 2},
        # Invalid alongside valid suppresses direction
        {"code": 3401, "standardCIDcode": "", "system": 2},
        {"code": 3401, "standardCIDcode": None, "system": 2},
        {"code": 3401, "standardCIDcode": "03401", "system": 2},
        {"code": True, "standardCIDcode": 3401, "system": 2},
        {"code": 3401.0, "standardCIDcode": 3401, "system": 2},
        # Non-code fields must never infer direction
        {"action": "arm", "mode": "away", "status": "armed", "system": 2},
    ],
)
def test_arm_disarm_unknown_invalid_and_conflict_suppress_direction_only(
    cid_obj: dict[str, object],
) -> None:
    assert decode_cid_fields("armAndDisarm", cid_obj) == CIDDetails(
        zone_id=None,
        area_id=2,
        direction=None,
        arming_mode=None,
    )


def test_zone_alarm_tamper_and_non_live_cid_types() -> None:
    # zoneAlarmTamper: exact zone 0..65535 including 0 with no offset, never sets direction/arming_mode
    assert decode_cid_fields(
        "zoneAlarmTamper",
        {"zone": 0, "system": 0, "code": 3401, "standardCIDcode": 3401},
    ) == CIDDetails(zone_id=0, area_id=0, direction=None, arming_mode=None)

    assert decode_cid_fields(
        "zoneAlarmTamper",
        {"zone": "00042", "system": "65535"},
    ) == CIDDetails(zone_id=42, area_id=65535)

    # Non-live or unknown CID types always return EMPTY_CID_DETAILS
    assert (
        decode_cid_fields(None, {"zone": 1, "system": 1, "code": 3401})
        == EMPTY_CID_DETAILS
    )
    assert (
        decode_cid_fields("otherType", {"zone": 1, "system": 1, "code": 3401})
        == EMPTY_CID_DETAILS
    )


def test_decode_xml_cid_details_leaf_duplicate_and_nested_handling() -> None:
    def _el(tag: str, text: str | None = None, child: ET.Element | None = None) -> ET.Element:
        el = ET.Element(tag)
        el.text = text
        if child is not None:
            el.append(child)
        return el

    assert decode_xml_cid_details(
        "zoneAlarmTamper",
        {"zone": [_el("zone", "0")], "system": [_el("system", "002")]},
    ) == CIDDetails(zone_id=0, area_id=2)

    # Nested child inside <zone> or duplicate <system> rejected independently
    assert decode_xml_cid_details(
        "zoneAlarmTamper",
        {
            "zone": [_el("zone", "1", _el("sub", "2"))],
            "system": [_el("system", "1"), _el("system", "1")],
        },
    ) == EMPTY_CID_DETAILS

    # Empty <standardCIDcode/> alongside valid <code> suppresses direction
    assert decode_xml_cid_details(
        "armAndDisarm",
        {
            "code": [_el("code", "1401")],
            "standardCIDcode": [_el("standardCIDcode", None)],
            "system": [_el("system", "1")],
        },
    ) == CIDDetails(area_id=1)

    # Duplicate <standardCIDcode> suppresses direction even if values match
    assert decode_xml_cid_details(
        "armAndDisarm",
        {
            "standardCIDcode": [_el("standardCIDcode", "3441"), _el("standardCIDcode", "3441")],
            "system": [_el("system", "3")],
        },
    ) == CIDDetails(area_id=3)
