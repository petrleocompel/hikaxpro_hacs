"""Bounded, privacy-safe Contact ID (CID) metadata decoding for AX Pro events.

Pure standard-library helpers. No logging, no disk writes, no network access,
and no retention of raw payload strings, usernames, or unknown values.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Final
import xml.etree.ElementTree as ET

MAX_CID_NUMERIC_ID: Final[int] = 65535
_MAX_NUMERIC_ID_DIGITS: Final[int] = 8
_UINT16_STR_RE: Final[re.Pattern[str]] = re.compile(
    rf"[0-9]{{1,{_MAX_NUMERIC_ID_DIGITS}}}"
)
_CID_CODE_STR_RE: Final[re.Pattern[str]] = re.compile(r"[0-9]{4}")

CID_DIRECTIONS: Final[tuple[str, ...]] = ("arm", "disarm")
CID_ARMING_MODES: Final[tuple[str, ...]] = ("away", "stay", "automatic")

# Hikvision AX PRO official user manual Appendix G arm/disarm CID mappings.
ARM_DISARM_CODE_MAP: Final[dict[int, tuple[str, str | None]]] = {
    1401: ("disarm", None),
    3401: ("arm", "away"),
    3441: ("arm", "stay"),
    1403: ("disarm", "automatic"),
    3403: ("arm", "automatic"),
}


@dataclass(frozen=True, slots=True)
class CIDDetails:
    """Bounded metadata extracted from a unique active CIDEvent/cidEvent object."""

    zone_id: int | None = None
    area_id: int | None = None
    direction: str | None = None
    arming_mode: str | None = None


EMPTY_CID_DETAILS: Final[CIDDetails] = CIDDetails()


def parse_cid_uint16(value: object) -> int | None:
    """Parse a bounded 0..65535 integer from a real int or short ASCII digit string."""
    if type(value) is int:
        return value if 0 <= value <= MAX_CID_NUMERIC_ID else None
    if type(value) is str and _UINT16_STR_RE.fullmatch(value) is not None:
        parsed = int(value)
        return parsed if 0 <= parsed <= MAX_CID_NUMERIC_ID else None
    return None


def parse_cid_code(value: object) -> int | None:
    """Parse an exact four-digit CID code from a real int or 4-digit ASCII string."""
    if type(value) is int:
        return value if 1000 <= value <= 9999 else None
    if type(value) is str and _CID_CODE_STR_RE.fullmatch(value) is not None:
        return int(value)
    return None


def _decode_arm_disarm_direction(
    has_code: bool,
    raw_code: object,
    has_standard_code: bool,
    raw_standard_code: object,
) -> tuple[str | None, str | None]:
    """Resolve (direction, arming_mode) from 'code' and/or 'standardCIDcode'."""
    if not has_code and not has_standard_code:
        return None, None
    resolved: int | None = None
    if has_code:
        resolved = parse_cid_code(raw_code)
        if resolved is None:
            return None, None
    if has_standard_code:
        standard = parse_cid_code(raw_standard_code)
        if standard is None:
            return None, None
        if resolved is not None and standard != resolved:
            return None, None
        resolved = standard
    if resolved is None:
        return None, None
    mapped = ARM_DISARM_CODE_MAP.get(resolved)
    if mapped is None:
        return None, None
    return mapped


def decode_cid_fields(
    cid_type: str | None,
    cid_obj: Mapping[str, object],
) -> CIDDetails:
    """Decode direct CID fields from a JSON object or normalized XML leaves."""
    if cid_type not in ("zoneAlarmTamper", "armAndDisarm"):
        return EMPTY_CID_DETAILS

    area_id = parse_cid_uint16(cid_obj["system"]) if "system" in cid_obj else None

    if cid_type == "zoneAlarmTamper":
        zone_id = parse_cid_uint16(cid_obj["zone"]) if "zone" in cid_obj else None
        if zone_id is None and area_id is None:
            return EMPTY_CID_DETAILS
        return CIDDetails(zone_id=zone_id, area_id=area_id)

    direction, arming_mode = _decode_arm_disarm_direction(
        "code" in cid_obj,
        cid_obj.get("code"),
        "standardCIDcode" in cid_obj,
        cid_obj.get("standardCIDcode"),
    )
    if area_id is None and direction is None and arming_mode is None:
        return EMPTY_CID_DETAILS
    return CIDDetails(
        zone_id=None,
        area_id=area_id,
        direction=direction,
        arming_mode=arming_mode,
    )


def _xml_single_leaf_text(nodes: Sequence[ET.Element] | None) -> str | None:
    """Return exact text for a unique leaf XML element, or None if missing/duplicate/nested."""
    if nodes is None or len(nodes) != 1:
        return None
    node = nodes[0]
    if len(node) != 0:
        return None
    return node.text


def decode_xml_cid_details(
    cid_type: str | None,
    observed_children: Mapping[str, Sequence[ET.Element]],
) -> CIDDetails:
    """Extract bounded CIDDetails from direct XML children of a unique active CIDEvent/cidEvent."""
    # Preserve the distinction between an absent field and a malformed one.
    # A duplicate or nested code must invalidate a second, valid code too.
    return decode_cid_fields(
        cid_type,
        {
            name: _xml_single_leaf_text(observed_children[name])
            for name in ("zone", "system", "code", "standardCIDcode")
            if name in observed_children
        },
    )
