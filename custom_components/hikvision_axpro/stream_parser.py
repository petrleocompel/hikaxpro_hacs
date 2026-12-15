"""Bounded incremental multipart JSON/XML parser for AX Pro alertStream.

Pure standard-library parser. No logging, no disk writes, no network access,
and no retention of raw payload bytes, identifiers, or unknown tokens.
"""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
from email.message import Message
import hashlib
import json
import math
import re
import secrets
from typing import Final
import xml.etree.ElementTree as ET

from .cid_details import (
    CIDDetails as CIDDetails,
    EMPTY_CID_DETAILS,
    decode_cid_fields,
    decode_xml_cid_details,
)

COUNT_KEYS: Final[tuple[str, ...]] = (
    "heartbeat_videoloss_inactive",
    "heartbeat_active",
    "cid_zone_alarm_tamper",
    "cid_arm_and_disarm",
    "cid_active_other",
    "cid_inactive",
    "other_messages",
)

CID_SHAPE_FLAGS: Final[tuple[str, ...]] = (
    "container",
    "uppercase",
    "lowercase",
    "ambiguous",
    "type",
    "zone_alarm_tamper",
    "arm_and_disarm",
    "code",
    "zone",
    "system",
    "trigger",
    "upload",
    "code_1103",
)

MESSAGE_SHAPE_FLAGS: Final[tuple[str, ...]] = (
    *CID_SHAPE_FLAGS,
    "pir",
)

MAX_PARTS: Final[int] = 256
MAX_PART_BYTES: Final[int] = 1024 * 1024
MAX_PART_HEADER_BYTES: Final[int] = 64 * 1024
MAX_XML_DEPTH: Final[int] = 32
MAX_XML_ELEMENTS: Final[int] = 2048
_MAX_BOUNDARY_PADDING: Final[int] = 256

_SUPPORTED_MULTIPART_MEDIA: Final[frozenset[str]] = frozenset(
    {
        "multipart/mixed",
        "multipart/form-data",
        "multipart/x-mixed-replace",
    }
)
_BOUNDARY_RE: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z0-9'()+_,./:=? -]{1,70}"
)
_CONTENT_LENGTH_RE: Final[re.Pattern[str]] = re.compile(r"[0-9]{1,10}")
_XML_ENCODING_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"""^(?:\xef\xbb\xbf)?<\?xml\s+[^?]*?\bencoding\s*=\s*(['"])([^'"]*)\1""",
    re.IGNORECASE,
)
_XML_ENCODINGS: Final[dict[str, str]] = {
    "utf-8": "utf-8",
    "utf8": "utf-8",
    "us-ascii": "ascii",
    "ascii": "ascii",
    "iso-8859-1": "iso-8859-1",
    "latin-1": "iso-8859-1",
    "latin1": "iso-8859-1",
}
_CID_CONTAINERS: Final[frozenset[str]] = frozenset({"CIDEvent", "cidEvent"})
_CID_TYPE_FLAGS: Final[dict[str, str]] = {
    "zoneAlarmTamper": "zone_alarm_tamper",
    "armAndDisarm": "arm_and_disarm",
}
_CID_SCALAR_FIELDS: Final[tuple[str, ...]] = (
    "code",
    "zone",
    "system",
    "trigger",
    "upload",
)
_CID_OBSERVED_XML_FIELDS: Final[frozenset[str]] = frozenset(
    ("type", *_CID_SCALAR_FIELDS, "standardCIDcode")
)
_EMPTY_FLAGS: Final[frozenset[str]] = frozenset()
_AMBIGUOUS_FLAGS: Final[frozenset[str]] = frozenset({"ambiguous"})
_PIR_FLAGS: Final[frozenset[str]] = frozenset({"pir"})
_LIVE_EVENT_KEYS: Final[frozenset[str]] = frozenset(
    {"cid_zone_alarm_tamper", "cid_arm_and_disarm"}
)
_LIVE_DIGEST_BYTES: Final[int] = 16
_LIVE_KEY_BYTES: Final[int] = hashlib.blake2s.MAX_KEY_SIZE

_STATE_SEEK_BOUNDARY: Final[int] = 0
_STATE_HEADERS: Final[int] = 1
_STATE_BODY_LENGTH_READ: Final[int] = 2
_STATE_BODY_LENGTH_SKIP: Final[int] = 3
_STATE_BODY_BOUNDARY_READ: Final[int] = 4
_STATE_BODY_BOUNDARY_SKIP: Final[int] = 5
_STATE_CLOSED: Final[int] = 6


def _parse_content_type(header_value: str | None) -> tuple[str, list[tuple[str, str | tuple[str, str | None, str]]]]:
    """Parse a Content-Type header using stdlib email.message.Message."""
    if not isinstance(header_value, str):
        return "", []
    if not header_value or "\r" in header_value or "\n" in header_value or "\x00" in header_value:
        return "", []
    msg = Message()
    msg["Content-Type"] = header_value
    params = msg.get_params(failobj=[])
    if not params:
        return "", []
    media = params[0][0].strip().lower()
    return media, params[1:]


def parse_multipart_content_type(header_value: str | None) -> str | None:
    """Return a validated multipart boundary from Content-Type, or None."""
    media, params = _parse_content_type(header_value)
    if media not in _SUPPORTED_MULTIPART_MEDIA:
        return None
    boundaries = [
        value for key, value in params if isinstance(key, str) and key.lower() == "boundary"
    ]
    if len(boundaries) != 1:
        return None
    boundary = boundaries[0]
    if not isinstance(boundary, str) or not boundary or boundary.endswith(" "):
        return None
    if not boundary.isascii() or _BOUNDARY_RE.fullmatch(boundary) is None:
        return None
    return boundary


def _is_ignored_media(media: str) -> bool:
    if not media:
        return False
    return (
        media.startswith("image/")
        or media.startswith("audio/")
        or media.startswith("video/")
        or media in {"application/octet-stream", "text/html", "application/xhtml+xml"}
    )


def _sniff_format(body: bytes) -> str | None:
    stripped = body.lstrip()
    if not stripped:
        return None
    if stripped.startswith(b"\xff\xd8\xff") or stripped.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    if stripped.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "xml"
    if len(stripped) >= 2 and (
        (stripped[0:1] == b"<" and stripped[1:2] == b"\x00")
        or (stripped[0:1] == b"\x00" and stripped[1:2] == b"<")
    ):
        return "xml"
    if b"\x00" in body[:200]:
        return None
    if stripped.startswith(b"\xef\xbb\xbf"):
        stripped = stripped[3:].lstrip()
    if stripped.startswith(b"<"):
        return "xml"
    if stripped.startswith((b"{", b"[")):
        return "json"
    return None


def _decode_xml(body: bytes) -> str | None:
    """Decode XML bytes explicitly so Expat cannot choose arbitrary encodings."""
    if body.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return None
    try:
        if body.startswith((b"\xff\xfe", b"\xfe\xff")):
            return body.decode("utf-16")
        if body[:1] in (b"<", b" ", b"\t", b"\r", b"\n") and body[1:2] == b"\x00":
            return body.decode("utf-16-le")
        if body[:1] == b"\x00" and body[1:2] in (b"<", b" ", b"\t", b"\r", b"\n"):
            return body.decode("utf-16-be")
        if b"\x00" in body:
            return None
        match = _XML_ENCODING_RE.match(body)
        if match is None:
            return body.decode("utf-8-sig")
        codec = _XML_ENCODINGS.get(match.group(2).decode("ascii").lower())
        return body.decode(codec) if codec else None
    except UnicodeError:
        return None


class _UnsafeXmlError(Exception):
    """Raised when XML contains a DTD/entity declaration or exceeds safety bounds."""


class _SafeTreeBuilder(ET.TreeBuilder):
    """TreeBuilder that rejects DOCTYPE/entities and enforces depth/element bounds."""

    def __init__(self) -> None:
        super().__init__()
        self._depth = 0
        self._elements = 0

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise _UnsafeXmlError

    def start(self, tag: str, attrs: dict[str, str]) -> ET.Element:
        self._depth += 1
        self._elements += 1
        if self._depth > MAX_XML_DEPTH or self._elements > MAX_XML_ELEMENTS:
            raise _UnsafeXmlError
        return super().start(tag, attrs)

    def end(self, tag: str) -> ET.Element:
        self._depth -= 1
        return super().end(tag)


def _local_name(tag: str) -> str:
    if tag.startswith("{"):
        _, _, name = tag.partition("}")
        return name
    return tag


def _classify_fields(
    event_type: str | None,
    event_state: str | None,
    cid_type: str | None,
) -> str:
    """Map extracted single-record fields to a fixed safe key in COUNT_KEYS."""
    if event_type == "videoloss" and event_state == "inactive":
        return "heartbeat_videoloss_inactive"
    if event_type == "heartBeat" and event_state == "active":
        return "heartbeat_active"
    if event_type == "cidEvent" and event_state == "active":
        if cid_type == "zoneAlarmTamper":
            return "cid_zone_alarm_tamper"
        if cid_type == "armAndDisarm":
            return "cid_arm_and_disarm"
        return "cid_active_other"
    if event_type == "cidEvent" and event_state == "inactive":
        return "cid_inactive"
    return "other_messages"


def _is_usable_json_scalar(value: object) -> bool:
    """Return True for a non-empty string or finite non-bool number (including 0)."""
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _observe_xml_cid(
    cid_elements: list[tuple[str, ET.Element]],
    *,
    extract_details: bool = False,
) -> tuple[str | None, frozenset[str], CIDDetails]:
    """Extract recognized CID type, allowlisted shape flags, and bounded details from one XML alert."""
    if not cid_elements:
        return None, _EMPTY_FLAGS, EMPTY_CID_DETAILS
    if len(cid_elements) > 1:
        return None, _AMBIGUOUS_FLAGS, EMPTY_CID_DETAILS

    cid_name, cid_el = cid_elements[0]
    if (cid_el.text or "").strip():
        return None, _AMBIGUOUS_FLAGS, EMPTY_CID_DETAILS

    observed_children: dict[str, list[ET.Element]] = {}
    for grandchild in cid_el:
        if (grandchild.tail or "").strip():
            return None, _AMBIGUOUS_FLAGS, EMPTY_CID_DETAILS
        if not isinstance(grandchild.tag, str):
            continue
        field_name = _local_name(grandchild.tag)
        if field_name in _CID_OBSERVED_XML_FIELDS:
            observed_children.setdefault(field_name, []).append(grandchild)

    flags: set[str] = {
        "container",
        "uppercase" if cid_name == "CIDEvent" else "lowercase",
    }

    cid_type: str | None = None
    type_nodes = observed_children.get("type")
    if type_nodes is not None and len(type_nodes) == 1:
        type_node = type_nodes[0]
        if len(type_node) == 0:
            stripped = (type_node.text or "").strip()
            if stripped:
                flags.add("type")
                type_flag = _CID_TYPE_FLAGS.get(stripped)
                if type_flag is not None:
                    cid_type = stripped
                    flags.add(type_flag)

    for field in _CID_SCALAR_FIELDS:
        nodes = observed_children.get(field)
        if nodes is not None and len(nodes) == 1:
            node = nodes[0]
            if len(node) == 0:
                raw_text = node.text or ""
                if raw_text.strip():
                    flags.add(field)
                    if field == "code" and raw_text == "1103":
                        flags.add("code_1103")

    details = (
        decode_xml_cid_details(cid_type, observed_children)
        if extract_details
        else EMPTY_CID_DETAILS
    )
    return cid_type, frozenset(flags), details


def _observe_xml(body: bytes) -> tuple[str, frozenset[str], CIDDetails] | None:
    text = _decode_xml(body)
    if text is None:
        return None
    try:
        parser = ET.XMLParser(target=_SafeTreeBuilder())
        parser.feed(text)
        root = parser.close()
    except (
        _UnsafeXmlError,
        ET.ParseError,
        LookupError,
        ValueError,
        UnicodeError,
        OverflowError,
        RecursionError,
    ):
        return None

    if root is None or not isinstance(root.tag, str):
        return None
    if _local_name(root.tag) != "EventNotificationAlert":
        return None

    event_types: list[str] = []
    event_states: list[str] = []
    cid_elements: list[tuple[str, ET.Element]] = []

    for child in root:
        if not isinstance(child.tag, str):
            continue
        name = _local_name(child.tag)
        if name == "eventType":
            if len(child) > 0:
                return None
            event_types.append((child.text or "").strip())
        elif name == "eventState":
            if len(child) > 0:
                return None
            event_states.append((child.text or "").strip())
        elif name in _CID_CONTAINERS:
            cid_elements.append((name, child))

    # Avoid merging fields across multiple records in one XML envelope.
    if len(event_types) > 1 or len(event_states) > 1:
        return None

    event_type = event_types[0] if event_types and event_types[0] else None
    event_state = event_states[0] if event_states and event_states[0] else None

    if event_type == "cidEvent":
        cid_type, flags, details = _observe_xml_cid(
            cid_elements,
            extract_details=(event_state == "active"),
        )
    elif event_type == "PIR":
        cid_type, flags, details = None, _PIR_FLAGS, EMPTY_CID_DETAILS
    else:
        cid_type, flags, details = None, _EMPTY_FLAGS, EMPTY_CID_DETAILS

    return _classify_fields(event_type, event_state, cid_type), flags, details


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Ambiguous duplicate fields must never select an event or heartbeat."""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return obj


def _observe_json_cid(
    payload: dict[str, object],
    *,
    extract_details: bool = False,
) -> tuple[str | None, frozenset[str], CIDDetails]:
    """Extract recognized CID type, allowlisted shape flags, and bounded details from one JSON alert."""
    cid_present = [key for key in _CID_CONTAINERS if key in payload]
    if not cid_present:
        return None, _EMPTY_FLAGS, EMPTY_CID_DETAILS
    if len(cid_present) > 1:
        return None, _AMBIGUOUS_FLAGS, EMPTY_CID_DETAILS

    cid_key = cid_present[0]
    cid_obj = payload.get(cid_key)
    if not isinstance(cid_obj, dict):
        return None, _AMBIGUOUS_FLAGS, EMPTY_CID_DETAILS

    flags: set[str] = {
        "container",
        "uppercase" if cid_key == "CIDEvent" else "lowercase",
    }

    cid_type: str | None = None
    raw_cid_type = cid_obj.get("type")
    if isinstance(raw_cid_type, str):
        stripped = raw_cid_type.strip()
        if stripped:
            flags.add("type")
            type_flag = _CID_TYPE_FLAGS.get(stripped)
            if type_flag is not None:
                cid_type = stripped
                flags.add(type_flag)

    for field in _CID_SCALAR_FIELDS:
        if field in cid_obj:
            raw_val = cid_obj[field]
            if _is_usable_json_scalar(raw_val):
                flags.add(field)
                if field == "code" and (
                    (type(raw_val) is int and raw_val == 1103)
                    or (isinstance(raw_val, str) and raw_val == "1103")
                ):
                    flags.add("code_1103")

    details = (
        decode_cid_fields(cid_type, cid_obj)
        if extract_details
        else EMPTY_CID_DETAILS
    )
    return cid_type, frozenset(flags), details


def _observe_json(body: bytes) -> tuple[str, frozenset[str], CIDDetails] | None:
    try:
        payload = json.loads(body.decode("utf-8-sig"), object_pairs_hook=_unique_json_object)
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
        OverflowError,
        RecursionError,
    ):
        return None

    # A single-object array can be unwrapped; multi-item arrays are ignored so
    # fields from separate records are never combined.
    if isinstance(payload, list):
        if len(payload) != 1 or not isinstance(payload[0], dict):
            return None
        payload = payload[0]

    if not isinstance(payload, dict):
        return None

    wrapped = False
    if "EventNotificationAlert" in payload:
        inner = payload.get("EventNotificationAlert")
        if not isinstance(inner, dict) or "eventType" in payload or "eventState" in payload:
            return None
        payload = inner
        wrapped = True

    raw_event_type = payload.get("eventType")
    event_type = (
        raw_event_type.strip()
        if isinstance(raw_event_type, str) and raw_event_type.strip()
        else None
    )
    if not wrapped and event_type is None:
        return None

    raw_event_state = payload.get("eventState")
    event_state = (
        raw_event_state.strip()
        if isinstance(raw_event_state, str) and raw_event_state.strip()
        else None
    )

    if event_type == "cidEvent":
        cid_type, flags, details = _observe_json_cid(
            payload,
            extract_details=(event_state == "active"),
        )
    elif event_type == "PIR":
        cid_type, flags, details = None, _PIR_FLAGS, EMPTY_CID_DETAILS
    else:
        cid_type, flags, details = None, _EMPTY_FLAGS, EMPTY_CID_DETAILS

    return _classify_fields(event_type, event_state, cid_type), flags, details


def _observe_part(
    media_type: str | None,
    body: bytes,
) -> tuple[str, frozenset[str], CIDDetails] | None:
    """Parse one complete part once into (count_key, fixed_shape_flags, cid_details), or None."""
    if not body or len(body) > MAX_PART_BYTES or not body.strip():
        return None
    media = media_type.strip().lower() if isinstance(media_type, str) else ""
    if _is_ignored_media(media):
        return None

    if media in {"application/xml", "text/xml"}:
        fmt: str | None = "xml"
    elif media == "application/json":
        fmt = "json"
    else:
        fmt = _sniff_format(body)

    if fmt == "xml":
        return _observe_xml(body)
    if fmt == "json":
        return _observe_json(body)
    return None


def classify_part(media_type: str | None, body: bytes) -> str | None:
    """Classify one complete part body into a key in COUNT_KEYS, or None."""
    observed = _observe_part(media_type, body)
    return observed[0] if observed is not None else None


def _check_after_delimiter(
    buf: bytearray,
    delim_end: int,
    match_start: int,
) -> tuple[str, int, int] | None:
    """Validate bytes following b'--' + boundary.

    Returns:
      ("close", match_start, end_pos) for closing delimiter '--boundary--'
      ("next", match_start, end_pos) for part delimiter '--boundary[SP/TAB]*(CRLF|LF)'
      ("need_more", match_start, 0) when more bytes are required to decide
      None when bytes following delimiter do not form a valid boundary line
    """
    n = len(buf)
    p = delim_end
    if p >= n:
        return ("need_more", match_start, 0)
    if buf[p] == 0x2D:  # '-'
        if p + 1 >= n:
            return ("need_more", match_start, 0)
        if buf[p + 1] == 0x2D:  # '--'
            return ("close", match_start, p + 2)
        return None

    pad_end = min(n, p + _MAX_BOUNDARY_PADDING)
    while p < pad_end and buf[p] in (0x20, 0x09):
        p += 1
    if p >= n:
        return ("need_more", match_start, 0)
    if buf[p] == 0x0A:  # '\n'
        return ("next", match_start, p + 1)
    if buf[p] == 0x0D:  # '\r'
        if p + 1 >= n:
            return ("need_more", match_start, 0)
        if buf[p + 1] == 0x0A:
            return ("next", match_start, p + 2)
        return None
    return None


def _find_boundary(
    buf: bytearray,
    delimiter: bytes,
    *,
    allow_start: bool,
) -> tuple[str, int, int]:
    """Scan buf for a boundary delimiter line.

    Returns:
      ("next", body_end, consume_end)
      ("close", body_end, consume_end)
      ("need_more", safe_prefix_len, 0)
      ("none", safe_prefix_len, 0)
    """
    n = len(buf)
    dlen = len(delimiter)

    if allow_start and n > 0:
        if n < dlen:
            if delimiter.startswith(buf):
                return ("need_more", 0, 0)
        elif buf.startswith(delimiter):
            checked = _check_after_delimiter(buf, dlen, 0)
            if checked is not None:
                return checked

    search_from = 0
    while search_from < n:
        nl = buf.find(b"\n", search_from)
        if nl < 0:
            break
        brk = nl - 1 if nl > 0 and buf[nl - 1] == 0x0D else nl
        dpos = nl + 1
        rem = n - dpos
        if rem < dlen:
            if delimiter.startswith(buf[dpos:]):
                return ("need_more", brk, 0)
        elif buf.startswith(delimiter, dpos):
            checked = _check_after_delimiter(buf, dpos + dlen, brk)
            if checked is not None:
                return checked
        search_from = nl + 1

    safe_prefix = n - 1 if n > 0 and buf[-1] == 0x0D else n
    return ("none", safe_prefix, 0)


def _parse_part_headers(header_blob: bytes) -> tuple[str, int | None]:
    """Extract normalized media type and optional valid Content-Length."""
    media = ""
    lengths: list[int] = []
    invalid_length = False

    text = header_blob.decode("iso-8859-1", "replace")
    for raw_line in text.splitlines():
        name, sep, value = raw_line.partition(":")
        if not sep:
            continue
        key = name.strip().lower()
        if key == "content-type" and not media:
            media, _ = _parse_content_type(value.strip())
        elif key == "content-length":
            token = value.strip()
            if _CONTENT_LENGTH_RE.fullmatch(token) is not None:
                lengths.append(int(token))
            else:
                invalid_length = True

    content_length: int | None = None
    if not invalid_length and lengths and len(set(lengths)) == 1:
        content_length = lengths[0]
    return media, content_length


class MultipartStreamParser:
    """Bounded incremental multipart parser updating fixed integer counters."""

    __slots__ = (
        "_delimiter",
        "_alternate",
        "_counts",
        "_max_parts",
        "_on_message",
        "_on_live",
        "_live_key",
        "_state",
        "_buf",
        "_allow_start",
        "_header_scan",
        "_line_start",
        "_part_media",
        "_part_body",
        "_remaining",
        "_completed_parts",
        "_closed",
        "_part_limit_reached",
    )

    def __init__(
        self,
        boundary: str,
        counts: MutableMapping[str, int],
        *,
        max_parts: int = MAX_PARTS,
        on_message: Callable[[str, frozenset[str]], None] | None = None,
        on_live: Callable[[str, bytes, CIDDetails], None] | None = None,
    ) -> None:
        token = boundary.encode("ascii")
        self._delimiter = b"--" + token
        # Some senders include the wire prefix in the boundary parameter.
        # Only the first delimiter can select this compatibility mode.
        self._alternate = token if token.startswith(b"--") and len(token) > 2 else None
        self._counts = counts
        self._max_parts = max_parts
        self._on_message = on_message
        self._on_live = on_live
        self._live_key = secrets.token_bytes(_LIVE_KEY_BYTES) if on_live is not None else None
        self._state = _STATE_SEEK_BOUNDARY
        self._buf = bytearray()
        self._header_scan = self._line_start = 0
        self._allow_start = True
        self._part_media = ""
        self._part_body = bytearray()
        self._remaining = 0
        self._completed_parts = 0
        self._closed = False
        self._part_limit_reached = False

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def part_limit_reached(self) -> bool:
        return self._part_limit_reached

    @property
    def completed_parts(self) -> int:
        return self._completed_parts

    def feed(self, chunk: bytes) -> None:
        """Process one incoming byte chunk incrementally."""
        if not chunk or self._closed or self._part_limit_reached:
            return
        self._buf.extend(chunk)
        self._advance()

    def finish(self) -> None:
        """Discard any incomplete buffered bytes on stream exit."""
        self._buf.clear()
        self._part_body.clear()

    def _record_complete_part(self, classify: bool) -> bool:
        """Classify (if requested), clear part buffer, and check MAX_PARTS.

        Returns True when the part limit has been reached.
        """
        observed: tuple[str, frozenset[str], CIDDetails] | None = None
        live_digest: bytes | None = None
        try:
            if classify:
                observed = _observe_part(self._part_media, bytes(self._part_body))
                if observed is not None:
                    key = observed[0]
                    self._counts[key] = self._counts.get(key, 0) + 1
                    if (
                        self._on_live is not None
                        and self._live_key is not None
                        and key in _LIVE_EVENT_KEYS
                    ):
                        live_digest = hashlib.blake2s(
                            self._part_body,
                            key=self._live_key,
                            digest_size=_LIVE_DIGEST_BYTES,
                        ).digest()
        finally:
            self._part_body.clear()
            self._part_media = ""

        self._completed_parts += 1
        if self._completed_parts >= self._max_parts:
            self._part_limit_reached = True
            self._buf.clear()

        if observed is not None:
            if self._on_message is not None:
                self._on_message(observed[0], observed[1])
            if live_digest is not None and self._on_live is not None:
                self._on_live(observed[0], live_digest, observed[2])

        return self._part_limit_reached

    def _begin_part(self, media: str, content_length: int | None) -> None:
        self._part_media = media
        self._part_body.clear()
        discard = _is_ignored_media(media)

        if content_length is not None:
            self._remaining = content_length
            if discard or content_length > MAX_PART_BYTES:
                self._state = _STATE_BODY_LENGTH_SKIP
            else:
                self._state = _STATE_BODY_LENGTH_READ
            return

        self._allow_start = True
        if discard:
            self._state = _STATE_BODY_BOUNDARY_SKIP
        else:
            self._state = _STATE_BODY_BOUNDARY_READ

    def _advance(self) -> None:
        while not self._closed and not self._part_limit_reached:
            if self._state == _STATE_SEEK_BOUNDARY:
                kind, safe_end, consume_end = _find_boundary(
                    self._buf,
                    self._delimiter,
                    allow_start=self._allow_start,
                )
                if self._alternate is not None:
                    alternate = _find_boundary(
                        self._buf, self._alternate, allow_start=self._allow_start
                    )
                    # Preserve either candidate across TCP splits. Prefer the
                    # standard form on ties, including genuine leading hyphens.
                    if alternate[1] < safe_end:
                        kind, safe_end, consume_end = alternate
                        if kind in ("next", "close"):
                            self._delimiter = self._alternate
                    if kind in ("next", "close"):
                        self._alternate = None
                if kind == "close":
                    self._closed = True
                    self._state = _STATE_CLOSED
                    self._buf.clear()
                    return
                if kind == "next":
                    del self._buf[:consume_end]
                    self._state = _STATE_HEADERS
                    continue
                if safe_end > 0:
                    del self._buf[:safe_end]
                    self._allow_start = False
                return

            if self._state == _STATE_HEADERS:
                # Resume at the first unscanned byte even for one-byte TCP reads.
                end = self._buf.find(b"\n", self._header_scan, MAX_PART_HEADER_BYTES)
                if end < 0:
                    if len(self._buf) < MAX_PART_HEADER_BYTES:
                        self._header_scan = len(self._buf)
                        return
                    # Keep the buffer for the boundary scanner to resynchronize.
                    self._line_start = self._header_scan = 0
                    self._allow_start = True
                    self._state = _STATE_BODY_BOUNDARY_SKIP
                    continue

                start = self._line_start
                line = self._buf[start:end].removesuffix(b"\r")
                if not line:
                    header_blob = bytes(self._buf[:start])
                    del self._buf[:end + 1]
                    self._line_start = self._header_scan = 0
                    self._begin_part(*_parse_part_headers(header_blob))
                    continue
                if line.startswith(self._delimiter):
                    # An aborted header block cannot set the next part's media type.
                    checked = _check_after_delimiter(self._buf, start + len(self._delimiter), start)
                    if checked is not None and checked[0] in ("next", "close"):
                        self._line_start = self._header_scan = 0
                        del self._buf[:end + 1]
                        if checked[0] == "close":
                            self._closed = True
                            self._state = _STATE_CLOSED
                            self._buf.clear()
                            return
                        continue
                self._line_start = self._header_scan = end + 1
                continue

            if self._state == _STATE_BODY_LENGTH_READ:
                if self._remaining > 0:
                    if not self._buf:
                        return
                    take = min(len(self._buf), self._remaining)
                    self._part_body.extend(self._buf[:take])
                    del self._buf[:take]
                    self._remaining -= take
                    if self._remaining > 0:
                        return
                if self._record_complete_part(classify=True):
                    return
                self._allow_start = True
                self._state = _STATE_SEEK_BOUNDARY
                continue

            if self._state == _STATE_BODY_LENGTH_SKIP:
                if self._remaining > 0:
                    if not self._buf:
                        return
                    take = min(len(self._buf), self._remaining)
                    del self._buf[:take]
                    self._remaining -= take
                    if self._remaining > 0:
                        return
                if self._record_complete_part(classify=False):
                    return
                self._allow_start = True
                self._state = _STATE_SEEK_BOUNDARY
                continue

            if self._state == _STATE_BODY_BOUNDARY_READ:
                kind, body_end, consume_end = _find_boundary(
                    self._buf,
                    self._delimiter,
                    allow_start=self._allow_start,
                )
                if kind in ("next", "close"):
                    oversized = len(self._part_body) + body_end > MAX_PART_BYTES
                    if not oversized and body_end > 0:
                        self._part_body.extend(self._buf[:body_end])
                    del self._buf[:consume_end]
                    if self._record_complete_part(classify=not oversized):
                        return
                    if kind == "close":
                        self._closed = True
                        self._state = _STATE_CLOSED
                        self._buf.clear()
                        return
                    self._state = _STATE_HEADERS
                    continue

                if body_end > 0:
                    if len(self._part_body) + body_end > MAX_PART_BYTES:
                        self._part_body.clear()
                        del self._buf[:body_end]
                        self._allow_start = False
                        self._state = _STATE_BODY_BOUNDARY_SKIP
                        continue
                    self._part_body.extend(self._buf[:body_end])
                    del self._buf[:body_end]
                    self._allow_start = False
                return

            if self._state == _STATE_BODY_BOUNDARY_SKIP:
                kind, safe_end, consume_end = _find_boundary(
                    self._buf,
                    self._delimiter,
                    allow_start=self._allow_start,
                )
                if kind in ("next", "close"):
                    del self._buf[:consume_end]
                    if self._record_complete_part(classify=False):
                        return
                    if kind == "close":
                        self._closed = True
                        self._state = _STATE_CLOSED
                        self._buf.clear()
                        return
                    self._state = _STATE_HEADERS
                    continue

                if safe_end > 0:
                    del self._buf[:safe_end]
                    self._allow_start = False
                return

            return
