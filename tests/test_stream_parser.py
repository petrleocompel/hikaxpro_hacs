"""Synthetic offline unit tests for incremental alertStream multipart parsing."""

from __future__ import annotations

import json
import pytest

from custom_components.hikvision_axpro import stream_parser
from custom_components.hikvision_axpro.stream_parser import (
    CID_SHAPE_FLAGS,
    CIDDetails,
    COUNT_KEYS,
    MAX_PART_BYTES,
    MAX_PART_HEADER_BYTES,
    MAX_PARTS,
    MAX_XML_DEPTH,
    MESSAGE_SHAPE_FLAGS,
    MultipartStreamParser,
    classify_part,
    parse_multipart_content_type,
)


def _fresh_counts() -> dict[str, int]:
    return dict.fromkeys(COUNT_KEYS, 0)


def _part(
    body: bytes,
    *,
    boundary: str = "boundary",
    content_type: str | None = "application/json",
    content_length: int | str | None = None,
    eol: bytes = b"\r\n",
    extra_headers: list[bytes] | None = None,
) -> bytes:
    lines = [b"--" + boundary.encode("ascii")]
    if content_type is not None:
        lines.append(f"Content-Type: {content_type}".encode("ascii"))
    if content_length is not None:
        lines.append(f"Content-Length: {content_length}".encode("ascii"))
    if extra_headers:
        lines.extend(extra_headers)
    return eol.join(lines) + eol + eol + body + eol


def _stream(
    parts: list[bytes],
    *,
    boundary: str = "boundary",
    close: bool = True,
    eol: bytes = b"\r\n",
    preamble: bytes = b"",
) -> bytes:
    closing = b"--" + boundary.encode("ascii") + b"--" + eol if close else b""
    return preamble + b"".join(parts) + closing


def test_count_keys_are_fixed_safe_tuple() -> None:
    assert isinstance(COUNT_KEYS, tuple)
    assert len(COUNT_KEYS) == len(set(COUNT_KEYS))
    assert COUNT_KEYS == (
        "heartbeat_videoloss_inactive",
        "heartbeat_active",
        "cid_zone_alarm_tamper",
        "cid_arm_and_disarm",
        "cid_active_other",
        "cid_inactive",
        "other_messages",
    )


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("multipart/mixed; boundary=boundary", "boundary"),
        ('multipart/mixed; boundary="MIME_boundary"', "MIME_boundary"),
        ('multipart/form-data; boundary="--boundary"', "--boundary"),
        (
            'MULTIPART/X-MIXED-REPLACE; charset=utf-8; BOUNDARY="abc=def:1/2"',
            "abc=def:1/2",
        ),
        ('multipart/mixed; boundary="part boundary"', "part boundary"),
        (f"multipart/mixed; boundary={'b' * 70}", "b" * 70),
    ],
)
def test_parse_multipart_content_type_valid(header: str, expected: str) -> None:
    assert parse_multipart_content_type(header) == expected


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "application/xml",
        "application/json",
        "text/html",
        "multipart/mixed",
        "multipart/alternative; boundary=abc",
        'multipart/mixed; boundary=""',
        'multipart/mixed; boundary="   "',
        'multipart/mixed; boundary="trailing "',
        'multipart/mixed; boundary="unclosed',
        "multipart/mixed; boundary=a; boundary=b",
        f"multipart/mixed; boundary={'b' * 71}",
        "multipart/mixed; boundary=abc\r\nX-Injected: 1",
        "multipart/mixed; boundary=abc\x00def",
        "multipart/mixed; boundary=café",
    ],
)
def test_parse_multipart_content_type_rejected(header: str | None) -> None:
    assert parse_multipart_content_type(header) is None


def test_classify_json_and_xml_messages() -> None:
    # Documented heartbeats
    hb_vl_json = json.dumps({"eventType": "videoloss", "eventState": "inactive"}).encode()
    hb_vl_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<EventNotificationAlert version="2.0" xmlns="http://www.isapi.org/ver20/XMLSchema">'
        b"<eventType>videoloss</eventType><eventState>inactive</eventState>"
        b"</EventNotificationAlert>"
    )
    hb_sub_json = json.dumps({"eventType": "heartBeat", "eventState": "active"}).encode()
    hb_sub_xml = (
        b'<EventNotificationAlert xmlns="http://www.hikvision.com/ver20/XMLSchema">'
        b"<eventType>heartBeat</eventType><eventState>active</eventState>"
        b"</EventNotificationAlert>"
    )

    assert classify_part("application/json", hb_vl_json) == "heartbeat_videoloss_inactive"
    assert classify_part("application/xml", hb_vl_xml) == "heartbeat_videoloss_inactive"
    assert classify_part("application/json", hb_sub_json) == "heartbeat_active"
    assert classify_part("text/xml", hb_sub_xml) == "heartbeat_active"

    # Issue #143 active cidEvent with nested zoneAlarmTamper (CIDEvent and cidEvent)
    tamper_json = json.dumps(
        {
            "ipAddress": "192.0.2.10",
            "macAddress": "00:11:22:33:44:55",
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"code": 1103, "type": "zoneAlarmTamper", "zone": 1, "system": 1},
        }
    ).encode()
    tamper_wrapped = json.dumps(
        {
            "EventNotificationAlert": {
                "eventType": "cidEvent",
                "eventState": "active",
                "cidEvent": {"type": "zoneAlarmTamper"},
            }
        }
    ).encode()
    tamper_single_array = json.dumps(
        [
            {
                "eventType": "cidEvent",
                "eventState": "active",
                "CIDEvent": {"type": "zoneAlarmTamper"},
            }
        ]
    ).encode()
    tamper_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<CIDEvent><type>zoneAlarmTamper</type><code>1103</code></CIDEvent>"
        b"</EventNotificationAlert>"
    )

    assert classify_part("application/json", tamper_json) == "cid_zone_alarm_tamper"
    assert classify_part("application/json", tamper_wrapped) == "cid_zone_alarm_tamper"
    assert classify_part("application/json", tamper_single_array) == "cid_zone_alarm_tamper"
    assert classify_part("application/xml", tamper_xml) == "cid_zone_alarm_tamper"

    # Active armAndDisarm (counts only, no arm/disarm direction inference)
    arm_json = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "armAndDisarm"},
        }
    ).encode()
    arm_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<cidEvent><type>armAndDisarm</type></cidEvent>"
        b"</EventNotificationAlert>"
    )
    assert classify_part("application/json", arm_json) == "cid_arm_and_disarm"
    assert classify_part("application/xml", arm_xml) == "cid_arm_and_disarm"

    # Active cidEvent with unknown or missing nested type
    cid_other_json = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "canaryUnknownCidType"},
        }
    ).encode()
    cid_no_container = json.dumps({"eventType": "cidEvent", "eventState": "active"}).encode()
    cid_dual_containers = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper"},
            "cidEvent": {"type": "armAndDisarm"},
        }
    ).encode()
    assert classify_part("application/json", cid_other_json) == "cid_active_other"
    assert classify_part("application/json", cid_no_container) == "cid_active_other"
    assert classify_part("application/json", cid_dual_containers) == "cid_active_other"

    # Inactive CID envelopes (never misclassified as active alarm/arm)
    cid_inactive_plain = json.dumps({"eventType": "cidEvent", "eventState": "inactive"}).encode()
    cid_inactive_nested = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "inactive",
            "CIDEvent": {"type": "zoneAlarmTamper"},
        }
    ).encode()
    cid_inactive_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>inactive</eventState>"
        b"<CIDEvent><type>armAndDisarm</type></CIDEvent>"
        b"</EventNotificationAlert>"
    )
    assert classify_part("application/json", cid_inactive_plain) == "cid_inactive"
    assert classify_part("application/json", cid_inactive_nested) == "cid_inactive"
    assert classify_part("application/xml", cid_inactive_xml) == "cid_inactive"

    # Other messages (non-heartbeat pairs, other event types, cidEvent without valid state)
    for payload in (
        {"eventType": "videoloss", "eventState": "active"},
        {"eventType": "heartBeat", "eventState": "inactive"},
        {"eventType": "PIR", "eventState": "active"},
        {"eventType": "VMD", "eventState": "active"},
        {"eventType": "cidEvent"},
        {"eventType": "cidEvent", "eventState": "unknown"},
        {"eventType": "canaryCustomEvent", "eventState": "active"},
        {"EventNotificationAlert": {"channelID": 1}},
    ):
        assert classify_part("application/json", json.dumps(payload).encode()) == "other_messages"


def test_avoid_merging_records_and_ignore_unknown_frames() -> None:
    # Multi-item JSON array must NOT merge fields across records.
    multi_array = json.dumps(
        [
            {"eventType": "cidEvent"},
            {"eventState": "active", "CIDEvent": {"type": "zoneAlarmTamper"}},
        ]
    ).encode()
    assert classify_part("application/json", multi_array) is None

    # Outer eventType mixed with EventNotificationAlert wrapper is ambiguous.
    mixed_wrapper = json.dumps(
        {
            "eventType": "videoloss",
            "EventNotificationAlert": {"eventState": "inactive"},
        }
    ).encode()
    assert classify_part("application/json", mixed_wrapper) is None

    # Nested eventType inside non-envelope object is not an alert envelope.
    nested_only = json.dumps(
        {"nested": {"eventType": "videoloss", "eventState": "inactive"}}
    ).encode()
    assert classify_part("application/json", nested_only) is None

    # Non-alert JSON objects, arrays, primitives, invalid JSON.
    for body in (b"{}", b'{"foo":"bar"}', b"[]", b"[1]", b"123", b'"text"', b"{bad"):
        assert classify_part("application/json", body) is None

    # Duplicate XML eventType or eventState siblings must not be merged.
    dup_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>videoloss</eventType>"
        b"<eventType>cidEvent</eventType>"
        b"<eventState>inactive</eventState>"
        b"</EventNotificationAlert>"
    )
    assert classify_part("application/xml", dup_xml) is None

    # Non-EventNotificationAlert XML root is ignored.
    other_root = b"<DeviceInfo><eventType>videoloss</eventType><eventState>inactive</eventState></DeviceInfo>"
    assert classify_part("application/xml", other_root) is None

    # Binary and HTML media types are ignored even if body looks like JSON/XML.
    valid_json = b'{"eventType":"videoloss","eventState":"inactive"}'
    assert classify_part("image/jpeg", valid_json) is None
    assert classify_part("application/octet-stream", valid_json) is None
    assert classify_part("text/html", b"<EventNotificationAlert/>") is None

    # Sniffed binary/JPEG/PNG without Content-Type is ignored.
    assert classify_part(None, b"\xff\xd8\xff\xe0binarydata") is None
    assert classify_part(None, b"\x89PNG\r\n\x1a\nbinarydata") is None
    assert classify_part(None, b"abc\x00def") is None


def test_safe_xml_rejects_dtd_entities_xxe_and_depth() -> None:
    samples = [
        b"<!DOCTYPE foo><EventNotificationAlert><eventType>videoloss</eventType><eventState>inactive</eventState></EventNotificationAlert>",
        (
            b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b"<EventNotificationAlert><eventType>&xxe;</eventType><eventState>inactive</eventState></EventNotificationAlert>"
        ),
        (
            b"<!DOCTYPE lolz ["
            b'<!ENTITY lol "lol">'
            b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
            b'<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">'
            b"]><EventNotificationAlert><eventType>&lol3;</eventType></EventNotificationAlert>"
        ),
        (
            b'<!DOCTYPE a [<!ENTITY % pe SYSTEM "http://example.invalid/a.dtd"> %pe;]>'
            b"<EventNotificationAlert><eventType>videoloss</eventType></EventNotificationAlert>"
        ),
        b"<EventNotificationAlert><eventType>&undefined;</eventType></EventNotificationAlert>",
        (b"<EventNotificationAlert>" + b"<a>" * (MAX_XML_DEPTH + 5) + b"</a>" * (MAX_XML_DEPTH + 5) + b"</EventNotificationAlert>"),
        b'<?xml version="1.0" encoding="utf-7"?><EventNotificationAlert><eventType>videoloss</eventType></EventNotificationAlert>',
        b"\xff\xfe\x00\x00<EventNotificationAlert/>",
    ]
    for sample in samples:
        assert classify_part("application/xml", sample) is None

    # Valid UTF-16 XML without DTD still parses cleanly.
    utf16_xml = (
        '<EventNotificationAlert><eventType>videoloss</eventType>'
        '<eventState>inactive</eventState></EventNotificationAlert>'
    ).encode("utf-16")
    assert classify_part("application/xml", utf16_xml) == "heartbeat_videoloss_inactive"

    # Deeply nested JSON triggering RecursionError is ignored cleanly.
    deep_json = b"[" * 5000 + b"]" * 5000
    assert classify_part("application/json", deep_json) is None


@pytest.mark.parametrize("chunk_size", [1, 2, 3, 7, 19, 128, 4096])
@pytest.mark.parametrize("eol", [b"\r\n", b"\n"])
def test_incremental_splits_crlf_lf_content_length_and_binary(
    chunk_size: int,
    eol: bytes,
) -> None:
    hb_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>videoloss</eventType><eventState>inactive</eventState>"
        b"</EventNotificationAlert>"
    )
    tamper_json = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper"},
            # Embedded text resembling boundary inside Content-Length body
            "eventDescription": "\r\n--MIME_boundary\r\nfake",
        }
    ).encode()
    arm_json = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "armAndDisarm"},
        }
    ).encode()
    # Body with false boundary prefix (not followed by EOL or --)
    false_bound_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>heartBeat</eventType><eventState>active</eventState>"
        b"<eventDescription>\n--MIME_boundary_extra\n</eventDescription>"
        b"</EventNotificationAlert>"
    )
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00\x01\x02" * 50

    payload = _stream(
        [
            _part(hb_xml, boundary="MIME_boundary", content_type="application/xml", eol=eol),
            _part(
                tamper_json,
                boundary="MIME_boundary",
                content_type="application/json",
                content_length=len(tamper_json),
                eol=eol,
            ),
            _part(
                jpeg_bytes,
                boundary="MIME_boundary",
                content_type="image/jpeg",
                content_length=len(jpeg_bytes),
                eol=eol,
            ),
            # No part headers (sniffed JSON)
            b"--MIME_boundary" + eol + eol + arm_json + eol,
            _part(
                false_bound_xml,
                boundary="MIME_boundary",
                content_type="application/xml",
                eol=eol,
            ),
            # Repeated zoneAlarmTamper counts each complete message separately.
            _part(
                tamper_json,
                boundary="MIME_boundary",
                content_type="application/json",
                content_length=len(tamper_json),
                eol=eol,
            ),
        ],
        boundary="MIME_boundary",
        eol=eol,
        preamble=b"ignored preamble" + eol,
    )

    counts = _fresh_counts()
    parser = MultipartStreamParser("MIME_boundary", counts)
    for i in range(0, len(payload), chunk_size):
        parser.feed(payload[i : i + chunk_size])
    parser.finish()

    assert parser.closed is True
    assert parser.part_limit_reached is False
    assert parser.completed_parts == 6
    assert counts == {
        "heartbeat_videoloss_inactive": 1,
        "heartbeat_active": 1,
        "cid_zone_alarm_tamper": 2,
        "cid_arm_and_disarm": 1,
        "cid_active_other": 0,
        "cid_inactive": 0,
        "other_messages": 0,
    }


def test_incomplete_frames_are_never_counted() -> None:
    complete_msg = b'{"eventType":"videoloss","eventState":"inactive"}'
    truncated_unframed = b'{"eventType":"cidEvent","eventState":"active","CIDEvent":{"type":"zoneAlarmTamper"}}'
    # Unframed part missing its terminating boundary at EOF
    raw_unframed = _stream(
        [
            _part(complete_msg, boundary="b"),
            b"--b\r\nContent-Type: application/json\r\n\r\n" + truncated_unframed,
        ],
        boundary="b",
        close=False,
    )
    counts = _fresh_counts()
    parser = MultipartStreamParser("b", counts)
    parser.feed(raw_unframed)
    parser.finish()
    assert counts["heartbeat_videoloss_inactive"] == 1
    assert counts["cid_zone_alarm_tamper"] == 0

    # Content-Length part cut short before declared length
    raw_short_len = (
        b"--b\r\nContent-Type: application/json\r\nContent-Length: 200\r\n\r\n"
        + truncated_unframed
    )
    counts2 = _fresh_counts()
    parser2 = MultipartStreamParser("b", counts2)
    parser2.feed(raw_short_len)
    parser2.finish()
    assert sum(counts2.values()) == 0
    assert parser2.completed_parts == 0


def test_oversized_parts_and_headers_skip_cleanly_and_continue() -> None:
    good = b'{"eventType":"heartBeat","eventState":"active"}'
    oversized_declared_len = MAX_PART_BYTES + 128
    # 1) Oversized part with Content-Length
    # 2) Oversized unframed part
    # 3) Oversized header block
    # 4) Valid part afterwards must still be classified!
    stream = (
        b"--b\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {oversized_declared_len}\r\n\r\n".encode("ascii")
        + b"x" * oversized_declared_len
        + b"\r\n--b\r\nContent-Type: application/json\r\n\r\n"
        + b"y" * (MAX_PART_BYTES + 64)
        + b"\r\n--b\r\nX-Huge: "
        + b"z" * (MAX_PART_HEADER_BYTES + 64)
        + b"\r\n\r\nignored\r\n"
        + _part(good, boundary="b")
        + b"--b--\r\n"
    )

    counts = _fresh_counts()
    parser = MultipartStreamParser("b", counts)
    for idx in range(0, len(stream), 16384):
        parser.feed(stream[idx : idx + 16384])
    parser.finish()

    assert parser.closed is True
    assert counts["heartbeat_active"] == 1
    assert sum(counts.values()) == 1


def test_invalid_and_conflicting_content_length_falls_back_to_boundary() -> None:
    body = b'{"eventType":"videoloss","eventState":"inactive"}'
    stream = _stream(
        [
            _part(body, boundary="b", content_length="not-a-number"),
            _part(
                body,
                boundary="b",
                content_length=10,
                extra_headers=[b"Content-Length: 20"],
            ),
            # Content-Length: 0 empty part
            _part(b"", boundary="b", content_length=0),
        ],
        boundary="b",
    )
    counts = _fresh_counts()
    parser = MultipartStreamParser("b", counts)
    parser.feed(stream)
    parser.finish()
    assert counts["heartbeat_videoloss_inactive"] == 2
    assert parser.completed_parts == 3


def test_aborted_headers_do_not_bleed_into_next_part() -> None:
    body = b'{"eventType":"cidEvent","eventState":"inactive"}'
    # First part declares image/jpeg but is aborted before blank line by next boundary.
    stream = (
        b"--b\r\nContent-Type: image/jpeg\r\n"
        b"--b\r\nContent-Type: application/json\r\n\r\n"
        + body
        + b"\r\n--b--\r\n"
    )
    counts = _fresh_counts()
    parser = MultipartStreamParser("b", counts)
    parser.feed(stream)
    parser.finish()
    assert counts["cid_inactive"] == 1


def test_part_limit_stops_at_max_parts() -> None:
    hb = b'{"eventType":"videoloss","eventState":"inactive"}'
    stream = _stream([_part(hb, boundary="b") for _ in range(MAX_PARTS + 10)], boundary="b")
    counts = _fresh_counts()
    parser = MultipartStreamParser("b", counts, max_parts=MAX_PARTS)
    parser.feed(stream)
    parser.finish()

    assert parser.part_limit_reached is True
    assert parser.completed_parts == MAX_PARTS
    assert counts["heartbeat_videoloss_inactive"] == MAX_PARTS


def test_unframed_binary_and_adjacent_content_length_boundary() -> None:
    hb = b'{"eventType":"videoloss","eventState":"inactive"}'
    # 1) Unframed image/jpeg (no Content-Length) followed by
    # 2) Content-Length part immediately abutting --b-- with no trailing CRLF
    stream = (
        b"--b\r\nContent-Type: image/jpeg\r\n\r\n"
        + b"\xff\xd8\xff\xe0"
        + b"\x00\x01\x02\x03" * 20
        + b"\r\n--b\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(hb)}\r\n\r\n".encode("ascii")
        + hb
        + b"--b--"
    )
    counts = _fresh_counts()
    parser = MultipartStreamParser("b", counts)
    for i in range(0, len(stream), 3):
        parser.feed(stream[i : i + 3])
    parser.finish()

    assert parser.closed is True
    assert parser.completed_parts == 2
    assert counts["heartbeat_videoloss_inactive"] == 1
    assert sum(counts.values()) == 1


@pytest.mark.parametrize("body", [
    b'{"eventType":"cidEvent","eventType":"videoloss","eventState":"inactive"}',
    b'{"eventType":"cidEvent","eventState":"inactive","eventState":"active"}',
    b'{"eventType":"cidEvent","eventState":"active","CIDEvent":{"type":"armAndDisarm","type":"zoneAlarmTamper"}}',
])
def test_duplicate_json_keys_are_inconclusive(body):
    assert classify_part("application/json", body) is None


def test_long_fragmented_header_is_scanned_incrementally():
    counts = _fresh_counts()
    parser = MultipartStreamParser("b", counts)
    parser.feed(b"--b\r\nX-Header: ")
    for _ in range(32 * 1024):
        parser.feed(b"x")
    parser.feed(b'\r\n\r\n{"eventType":"cidEvent","eventState":"inactive"}\r\n--b--\r\n')
    assert parser.closed and counts["cid_inactive"] == 1


@pytest.mark.parametrize("wire", ["boundary", "--boundary"])
@pytest.mark.parametrize("chunk_size", [1, 2, 7, 8192])
@pytest.mark.parametrize("preamble", [b"", b"preamble\r\n"])
def test_boundary_parameter_may_already_include_prefix(wire, chunk_size, preamble):
    counts = _fresh_counts()
    parser = MultipartStreamParser("--boundary", counts)
    message = b'{"eventType":"cidEvent","eventState":"inactive"}'
    body = _stream([
        _part(message, boundary=wire, content_length=len(message)),
        _part(message, boundary=wire),
    ], boundary=wire, preamble=preamble)
    for offset in range(0, len(body), chunk_size):
        parser.feed(body[offset:offset + chunk_size])
    assert parser.closed and parser.completed_parts == 2
    assert counts["cid_inactive"] == 2 and sum(counts.values()) == 2


@pytest.mark.parametrize("wire,other", [("boundary", "--boundary"), ("--boundary", "boundary")])
def test_first_delimiter_locks_framing(wire, other):
    counts = _fresh_counts()
    parser = MultipartStreamParser("--boundary", counts)
    message = b'{"eventType":"cidEvent","eventState":"inactive"}'
    parser.feed(_part(message, boundary=wire, content_length=len(message)))
    parser.feed(_stream([_part(message, boundary=other)], boundary=other))
    assert not parser.closed
    parser.feed(_stream([_part(message, boundary=wire)], boundary=wire))
    assert parser.closed and counts["cid_inactive"] == 2


def _observe_single(
    media_type: str | None,
    body: bytes,
    *,
    boundary: str = "boundary",
    chunk_size: int | None = None,
) -> tuple[dict[str, int], list[tuple[str, frozenset[str]]]]:
    counts = _fresh_counts()
    events: list[tuple[str, frozenset[str]]] = []
    parser = MultipartStreamParser(
        boundary,
        counts,
        on_message=lambda key, flags: events.append((key, flags)),
    )
    raw = _stream([_part(body, boundary=boundary, content_type=media_type)], boundary=boundary)
    if chunk_size is None:
        parser.feed(raw)
    else:
        for idx in range(0, len(raw), chunk_size):
            parser.feed(raw[idx : idx + chunk_size])
    parser.finish()
    return counts, events


def test_shape_flag_allowlists_are_fixed_safe_tuples() -> None:
    assert isinstance(CID_SHAPE_FLAGS, tuple)
    assert len(CID_SHAPE_FLAGS) == len(set(CID_SHAPE_FLAGS))
    assert CID_SHAPE_FLAGS == (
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
    assert isinstance(MESSAGE_SHAPE_FLAGS, tuple)
    assert len(MESSAGE_SHAPE_FLAGS) == len(set(MESSAGE_SHAPE_FLAGS))
    assert MESSAGE_SHAPE_FLAGS == (*CID_SHAPE_FLAGS, "pir")


def test_on_message_callback_contract_order_limit_and_single_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counts = _fresh_counts()
    # on_message must be keyword-only.
    with pytest.raises(TypeError):
        MultipartStreamParser("b", counts, lambda _k, _f: None)  # type: ignore[misc]

    json_calls = 0
    orig_json_loads = stream_parser.json.loads

    def counting_json_loads(*args, **kwargs):
        nonlocal json_calls
        json_calls += 1
        return orig_json_loads(*args, **kwargs)

    xml_calls = 0
    orig_xml_parser = stream_parser.ET.XMLParser

    def counting_xml_parser(*args, **kwargs):
        nonlocal xml_calls
        xml_calls += 1
        return orig_xml_parser(*args, **kwargs)

    monkeypatch.setattr(stream_parser.json, "loads", counting_json_loads)
    monkeypatch.setattr(stream_parser.ET, "XMLParser", counting_xml_parser)

    observed: list[tuple[str, frozenset[str], int, int, bool, int]] = []
    parser: MultipartStreamParser

    def on_message(key: str, flags: frozenset[str]) -> None:
        assert type(flags) is frozenset
        assert key in COUNT_KEYS
        assert flags <= set(MESSAGE_SHAPE_FLAGS)
        observed.append(
            (
                key,
                flags,
                counts[key],
                parser.completed_parts,
                parser.part_limit_reached,
                len(parser._part_body),
            )
        )

    parser = MultipartStreamParser("b", counts, max_parts=4, on_message=on_message)
    msg_json = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103},
        }
    ).encode()
    msg_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>videoloss</eventType><eventState>inactive</eventState>"
        b"</EventNotificationAlert>"
    )
    msg_ignored_jpeg = b"\xff\xd8\xff\xe0binary"
    msg_inactive = b'{"eventType":"cidEvent","eventState":"inactive"}'
    msg_after_limit = b'{"eventType":"heartBeat","eventState":"active"}'

    stream = _stream(
        [
            _part(msg_json, boundary="b", content_type="application/json"),
            _part(msg_ignored_jpeg, boundary="b", content_type="image/jpeg"),
            _part(msg_xml, boundary="b", content_type="application/xml"),
            _part(msg_inactive, boundary="b", content_type="application/json"),
            _part(msg_after_limit, boundary="b", content_type="application/json"),
        ],
        boundary="b",
    )
    parser.feed(stream)
    parser.finish()

    assert parser.part_limit_reached is True
    assert parser.completed_parts == 4
    # Exactly one parse per JSON/XML part up to max_parts; none for skipped binary or post-limit parts.
    assert json_calls == 2
    assert xml_calls == 1
    assert observed == [
        (
            "cid_zone_alarm_tamper",
            frozenset({"container", "uppercase", "type", "zone_alarm_tamper", "code", "code_1103"}),
            1,
            1,
            False,
            0,
        ),
        ("heartbeat_videoloss_inactive", frozenset(), 1, 3, False, 0),
        ("cid_inactive", frozenset(), 1, 4, True, 0),
    ]
    assert counts["heartbeat_active"] == 0


def test_on_message_heartbeat_vs_empty_inactive_and_non_cid() -> None:
    cases = [
        # Documented heartbeats always produce empty flags (even if bogus CIDEvent is attached).
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "videoloss",
                    "eventState": "inactive",
                    "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103},
                }
            ).encode(),
            "heartbeat_videoloss_inactive",
            frozenset(),
        ),
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>videoloss</eventType><eventState>inactive</eventState>"
                b"<CIDEvent><type>zoneAlarmTamper</type><code>1103</code></CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "heartbeat_videoloss_inactive",
            frozenset(),
        ),
        (
            "application/json",
            json.dumps({"eventType": "heartBeat", "eventState": "active"}).encode(),
            "heartbeat_active",
            frozenset(),
        ),
        (
            "application/xml",
            b"<EventNotificationAlert><eventType>heartBeat</eventType><eventState>active</eventState></EventNotificationAlert>",
            "heartbeat_active",
            frozenset(),
        ),
        # Empty inactive cidEvent (no CID container at all) -> empty flags.
        (
            "application/json",
            json.dumps({"eventType": "cidEvent", "eventState": "inactive"}).encode(),
            "cid_inactive",
            frozenset(),
        ),
        (
            "application/xml",
            b"<EventNotificationAlert><eventType>cidEvent</eventType><eventState>inactive</eventState></EventNotificationAlert>",
            "cid_inactive",
            frozenset(),
        ),
        # Inactive cidEvent with an empty container object -> container + casing only.
        (
            "application/json",
            json.dumps({"eventType": "cidEvent", "eventState": "inactive", "CIDEvent": {}}).encode(),
            "cid_inactive",
            frozenset({"container", "uppercase"}),
        ),
        (
            "application/xml",
            b"<EventNotificationAlert><eventType>cidEvent</eventType><eventState>inactive</eventState><cidEvent/></EventNotificationAlert>",
            "cid_inactive",
            frozenset({"container", "lowercase"}),
        ),
        # Non-CID other messages -> empty flags, except exact top-level eventType PIR.
        (
            "application/json",
            json.dumps({"eventType": "VMD", "eventState": "active"}).encode(),
            "other_messages",
            frozenset(),
        ),
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "PIR",
                    "eventState": "active",
                    "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103},
                }
            ).encode(),
            "other_messages",
            frozenset({"pir"}),
        ),
        (
            "application/xml",
            b"<EventNotificationAlert><eventType>PIR</eventType><eventState>active</eventState></EventNotificationAlert>",
            "other_messages",
            frozenset({"pir"}),
        ),
        (
            "application/json",
            json.dumps({"eventType": "pir", "eventState": "active"}).encode(),
            "other_messages",
            frozenset(),
        ),
        (
            "application/json",
            json.dumps({"eventType": "PIRMotion", "eventState": "active"}).encode(),
            "other_messages",
            frozenset(),
        ),
    ]

    for media, body, expected_key, expected_flags in cases:
        counts, events = _observe_single(media, body)
        assert counts[expected_key] == 1
        assert sum(counts.values()) == 1
        assert events == [(expected_key, expected_flags)]


def test_on_message_typed_inactive_json_and_xml() -> None:
    inactive_tamper_json = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "inactive",
            "CIDEvent": {
                "type": "zoneAlarmTamper",
                "code": "1103",
                "zone": 0,
                "system": 0,
            },
        }
    ).encode()
    inactive_arm_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>inactive</eventState>"
        b"<cidEvent>"
        b"<type>armAndDisarm</type><code>0</code><zone>0</zone>"
        b"<system>0</system><trigger>0</trigger><upload>2026-12-15T00:00:00Z</upload>"
        b"</cidEvent>"
        b"</EventNotificationAlert>"
    )
    inactive_unknown_type_json = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "inactive",
            "cidEvent": {"type": "canaryFutureCidType"},
        }
    ).encode()

    counts1, events1 = _observe_single("application/json", inactive_tamper_json)
    assert counts1["cid_inactive"] == 1
    assert counts1["cid_zone_alarm_tamper"] == 0
    assert events1 == [
        (
            "cid_inactive",
            frozenset(
                {
                    "container",
                    "uppercase",
                    "type",
                    "zone_alarm_tamper",
                    "code",
                    "code_1103",
                    "zone",
                    "system",
                }
            ),
        )
    ]

    counts2, events2 = _observe_single("application/xml", inactive_arm_xml)
    assert counts2["cid_inactive"] == 1
    assert counts2["cid_arm_and_disarm"] == 0
    assert events2 == [
        (
            "cid_inactive",
            frozenset(
                {
                    "container",
                    "lowercase",
                    "type",
                    "arm_and_disarm",
                    "code",
                    "zone",
                    "system",
                    "trigger",
                    "upload",
                }
            ),
        )
    ]

    counts3, events3 = _observe_single("application/json", inactive_unknown_type_json)
    assert counts3["cid_inactive"] == 1
    assert events3 == [("cid_inactive", frozenset({"container", "lowercase", "type"}))]


def test_on_message_active_issue_143_example_scalars_and_no_cross_record_bleed() -> None:
    # Documented issue #143 active zoneAlarmTamper example (JSON, wrapped, single-array, XML).
    issue_143_payload = {
        "ipAddress": "192.0.2.10",
        "macAddress": "00:11:22:33:44:55",
        "dateTime": "2024-12-12T10:00:01+01:00",
        "eventType": "cidEvent",
        "eventState": "active",
        "CIDEvent": {
            "code": 1103,
            "type": "zoneAlarmTamper",
            "zone": 1,
            "system": 1,
            "trigger": "2024-12-12T10:00:00Z",
            "upload": "2024-12-12T10:00:01Z",
        },
    }
    expected_143_flags = frozenset(
        {
            "container",
            "uppercase",
            "type",
            "zone_alarm_tamper",
            "code",
            "code_1103",
            "zone",
            "system",
            "trigger",
            "upload",
        }
    )
    issue_143_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<EventNotificationAlert version="2.0" xmlns="http://www.isapi.org/ver20/XMLSchema">'
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b'<CIDEvent version="2.0">'
        b"<type>zoneAlarmTamper</type><code>1103</code><zone>1</zone>"
        b"<system>1</system><trigger>2024-12-12T10:00:00Z</trigger><upload>2024-12-12T10:00:01Z</upload>"
        b"</CIDEvent>"
        b"</EventNotificationAlert>"
    )

    for media, body in (
        ("application/json", json.dumps(issue_143_payload).encode()),
        ("application/json", json.dumps({"EventNotificationAlert": issue_143_payload}).encode()),
        ("application/json", json.dumps([issue_143_payload]).encode()),
        ("application/xml", issue_143_xml),
    ):
        counts, events = _observe_single(media, body, chunk_size=7)
        assert counts["cid_zone_alarm_tamper"] == 1
        assert events == [("cid_zone_alarm_tamper", expected_143_flags)]

    # Verify explicit zeros, unusable values, strict code_1103 rules, and zero bleed across records.
    counts = _fresh_counts()
    events: list[tuple[str, frozenset[str]]] = []
    parser = MultipartStreamParser(
        "--boundary",
        counts,
        on_message=lambda key, flags: events.append((key, flags)),
    )
    parts = [
        # 1) Issue #143 active event
        _part(json.dumps(issue_143_payload).encode(), boundary="boundary"),
        # 2) Empty inactive right after must NOT inherit any flags from record 1
        _part(b'{"eventType":"cidEvent","eventState":"inactive"}', boundary="boundary"),
        # 3) Explicit zero scalars + non-1103 codes + unusable values
        _part(
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "active",
                    "cidEvent": {
                        "type": "armAndDisarm",
                        "code": " 1103 ",
                        "zone": 0,
                        "system": 0.0,
                        "trigger": False,
                        "upload": None,
                    },
                }
            ).encode(),
            boundary="boundary",
        ),
        # 4) Float 1103.0 and non-finite / empty / non-scalar fields
        _part(
            b'{"eventType":"cidEvent","eventState":"active","CIDEvent":'
            b'{"type":"   ","code":1103.0,"zone":NaN,"system":Infinity,"trigger":[],"upload":{}}}',
            boundary="boundary",
        ),
        # 5) XML padded code " 1103 " is a usable code but NOT exact '1103'; empty/nested tags ignored
        _part(
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent>"
                b"<code> 1103 </code><zone/><system>   </system>"
                b"<trigger><nested>1</nested></trigger><upload>0</upload>"
                b"</CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            boundary="boundary",
            content_type="application/xml",
        ),
    ]
    raw = _stream(parts, boundary="boundary")
    for idx in range(0, len(raw), 5):
        parser.feed(raw[idx : idx + 5])
    parser.finish()

    assert parser.closed is True
    assert events == [
        ("cid_zone_alarm_tamper", expected_143_flags),
        ("cid_inactive", frozenset()),
        (
            "cid_arm_and_disarm",
            frozenset({"container", "lowercase", "type", "arm_and_disarm", "code", "zone", "system"}),
        ),
        ("cid_active_other", frozenset({"container", "uppercase", "code"})),
        ("cid_active_other", frozenset({"container", "uppercase", "code", "upload"})),
    ]


def test_on_message_conflicts_ambiguous_and_malformed_containers() -> None:
    ambiguous_cases = [
        # Dual containers in JSON (active and inactive)
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "active",
                    "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103},
                    "cidEvent": {"type": "armAndDisarm"},
                }
            ).encode(),
            "cid_active_other",
        ),
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "inactive",
                    "CIDEvent": {},
                    "cidEvent": {},
                }
            ).encode(),
            "cid_inactive",
        ),
        # Malformed JSON container types
        (
            "application/json",
            json.dumps({"eventType": "cidEvent", "eventState": "active", "CIDEvent": None}).encode(),
            "cid_active_other",
        ),
        (
            "application/json",
            json.dumps({"eventType": "cidEvent", "eventState": "active", "CIDEvent": ["zoneAlarmTamper"]}).encode(),
            "cid_active_other",
        ),
        (
            "application/json",
            json.dumps({"eventType": "cidEvent", "eventState": "inactive", "cidEvent": "1103"}).encode(),
            "cid_inactive",
        ),
        (
            "application/json",
            json.dumps({"eventType": "cidEvent", "eventState": "active", "CIDEvent": True}).encode(),
            "cid_active_other",
        ),
        # Multiple XML containers
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent><type>zoneAlarmTamper</type></CIDEvent>"
                b"<cidEvent><type>armAndDisarm</type></cidEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_active_other",
        ),
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>inactive</eventState>"
                b"<CIDEvent><type>zoneAlarmTamper</type></CIDEvent>"
                b"<CIDEvent><type>zoneAlarmTamper</type></CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_inactive",
        ),
        # Malformed XML container (direct text or mixed child tail)
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent>1103</CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_active_other",
        ),
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent>stray<type>zoneAlarmTamper</type></CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_active_other",
        ),
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent><type>zoneAlarmTamper</type>tail</CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_active_other",
        ),
    ]

    for media, body, expected_key in ambiguous_cases:
        counts, events = _observe_single(media, body)
        assert counts[expected_key] == 1
        assert events == [(expected_key, frozenset({"ambiguous"}))]

    # XML duplicate sibling fields inside one container never pick either conflicting value.
    dup_xml_type = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<CIDEvent><type>zoneAlarmTamper</type><type>armAndDisarm</type></CIDEvent>"
        b"</EventNotificationAlert>"
    )
    _, dup_type_events = _observe_single("application/xml", dup_xml_type)
    assert dup_type_events == [("cid_active_other", frozenset({"container", "uppercase"}))]

    dup_xml_code = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<CIDEvent><type>zoneAlarmTamper</type><code>1103</code><code>1104</code></CIDEvent>"
        b"</EventNotificationAlert>"
    )
    _, dup_code_events = _observe_single("application/xml", dup_xml_code)
    assert dup_code_events == [
        (
            "cid_zone_alarm_tamper",
            frozenset({"container", "uppercase", "type", "zone_alarm_tamper"}),
        )
    ]

    # Strict duplicate rejection, multi-record arrays, mixed wrappers, and unsafe XML
    # must neither increment counters nor invoke on_message.
    rejected_cases = [
        ("application/json", b'{"eventType":"cidEvent","eventType":"videoloss","eventState":"inactive"}'),
        ("application/json", b'{"eventType":"cidEvent","eventState":"active","CIDEvent":{"code":1103,"code":1104}}'),
        (
            "application/json",
            json.dumps(
                [
                    {"eventType": "cidEvent"},
                    {"eventState": "active", "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103}},
                ]
            ).encode(),
        ),
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "EventNotificationAlert": {"eventState": "active", "CIDEvent": {"code": 1103}},
                }
            ).encode(),
        ),
        (
            "application/xml",
            (
                b'<!DOCTYPE x [<!ENTITY e "1103">]>'
                b"<EventNotificationAlert><eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent><code>&e;</code></CIDEvent></EventNotificationAlert>"
            ),
        ),
    ]
    for media, body in rejected_cases:
        counts, events = _observe_single(media, body)
        assert sum(counts.values()) == 0
        assert events == []

    # cidEvent without recognized eventState stays other_messages while preserving CID shape flags.
    missing_state_cid = json.dumps(
        {
            "eventType": "cidEvent",
            "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103},
        }
    ).encode()
    counts_ms, events_ms = _observe_single("application/json", missing_state_cid)
    assert counts_ms["other_messages"] == 1
    assert events_ms == [
        (
            "other_messages",
            frozenset({"container", "uppercase", "type", "zone_alarm_tamper", "code", "code_1103"}),
        )
    ]


def test_on_message_privacy_withholds_canaries_and_clears_buffers() -> None:
    canaries = [
        "CANARY_IP_192_0_2_99",
        "CANARY_MAC_AA_BB_CC",
        "CANARY_USER_ALICE",
        "CANARY_SECRET_PASS",
        "CANARY_ACCOUNT_4242",
        "CANARY_EVENT_TYPE",
        "CANARY_CID_TYPE",
        "CANARY_FIELD_NAME",
        "CANARY_FIELD_VAL",
        "CANARY_CODE_9876",
        "CANARY_ZONE_FRONT_DOOR",
        "CANARY_SYS_MAIN",
        "CANARY_TRIGGER_TS",
        "CANARY_UPLOAD_TS",
        "CANARY_ATTR_NAME",
        "CANARY_ATTR_VAL",
    ]
    json_cid_canary = json.dumps(
        {
            "ipAddress": "CANARY_IP_192_0_2_99",
            "macAddress": "CANARY_MAC_AA_BB_CC",
            "userName": "CANARY_USER_ALICE",
            "password": "CANARY_SECRET_PASS",
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {
                "type": "CANARY_CID_TYPE",
                "code": "CANARY_CODE_9876",
                "zone": "CANARY_ZONE_FRONT_DOOR",
                "system": "CANARY_SYS_MAIN",
                "trigger": "CANARY_TRIGGER_TS",
                "upload": "CANARY_UPLOAD_TS",
                "account": "CANARY_ACCOUNT_4242",
                "CANARY_FIELD_NAME": "CANARY_FIELD_VAL",
            },
        }
    ).encode()
    json_other_canary = json.dumps(
        {
            "eventType": "CANARY_EVENT_TYPE",
            "eventState": "active",
        }
    ).encode()
    xml_cid_canary = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>inactive</eventState>"
        b'<cidEvent CANARY_ATTR_NAME="CANARY_ATTR_VAL">'
        b"<type>CANARY_CID_TYPE</type>"
        b"<code>CANARY_CODE_9876</code>"
        b"<zone>CANARY_ZONE_FRONT_DOOR</zone>"
        b"<system>CANARY_SYS_MAIN</system>"
        b"<trigger>CANARY_TRIGGER_TS</trigger>"
        b"<upload>CANARY_UPLOAD_TS</upload>"
        b"<CANARY_FIELD_NAME>CANARY_FIELD_VAL</CANARY_FIELD_NAME>"
        b"</cidEvent>"
        b"</EventNotificationAlert>"
    )

    counts = _fresh_counts()
    events: list[tuple[str, frozenset[str]]] = []
    parser = MultipartStreamParser(
        "b",
        counts,
        on_message=lambda key, flags: events.append((key, flags)),
    )
    raw = _stream(
        [
            _part(json_cid_canary, boundary="b", content_type="application/json"),
            _part(json_other_canary, boundary="b", content_type="application/json"),
            _part(xml_cid_canary, boundary="b", content_type="application/xml"),
        ],
        boundary="b",
    )
    parser.feed(raw)
    parser.finish()

    assert events == [
        (
            "cid_active_other",
            frozenset({"container", "uppercase", "type", "code", "zone", "system", "trigger", "upload"}),
        ),
        ("other_messages", frozenset()),
        (
            "cid_inactive",
            frozenset({"container", "lowercase", "type", "code", "zone", "system", "trigger", "upload"}),
        ),
    ]
    serialized = repr((counts, events))
    for canary in canaries:
        assert canary not in serialized
    assert len(parser._buf) == 0
    assert len(parser._part_body) == 0
    assert parser._part_media == ""


def test_on_live_contract_digests_and_single_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counts = _fresh_counts()
    # on_live must be keyword-only.
    with pytest.raises(TypeError):
        MultipartStreamParser("b", counts, None, None)  # type: ignore[misc]

    blake_calls = 0
    orig_blake2s = stream_parser.hashlib.blake2s

    def counting_blake2s(*args, **kwargs):
        nonlocal blake_calls
        blake_calls += 1
        return orig_blake2s(*args, **kwargs)

    json_calls = 0
    orig_json_loads = stream_parser.json.loads

    def counting_json_loads(*args, **kwargs):
        nonlocal json_calls
        json_calls += 1
        return orig_json_loads(*args, **kwargs)

    xml_calls = 0
    orig_xml_parser = stream_parser.ET.XMLParser

    def counting_xml_parser(*args, **kwargs):
        nonlocal xml_calls
        xml_calls += 1
        return orig_xml_parser(*args, **kwargs)

    monkeypatch.setattr(stream_parser.hashlib, "blake2s", counting_blake2s)
    monkeypatch.setattr(stream_parser.json, "loads", counting_json_loads)
    monkeypatch.setattr(stream_parser.ET, "XMLParser", counting_xml_parser)

    tamper_json = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103, "zone": 1},
        }
    ).encode()
    tamper_json_diff = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103, "zone": 2},
        }
    ).encode()
    arm_xml = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<cidEvent><type>armAndDisarm</type></cidEvent>"
        b"</EventNotificationAlert>"
    )
    hb_json = b'{"eventType":"videoloss","eventState":"inactive"}'

    # Default on_live=None never hashes anything.
    p_default = MultipartStreamParser("b", _fresh_counts())
    p_default.feed(_stream([_part(tamper_json, boundary="b")], boundary="b"))
    p_default.finish()
    assert blake_calls == 0

    json_calls = 0
    xml_calls = 0
    trace: list[tuple[str, str, int, int, bool, int]] = []
    live_events: list[tuple[str, bytes, CIDDetails]] = []
    parser: MultipartStreamParser

    def on_message(key: str, _flags: frozenset[str]) -> None:
        trace.append(("msg", key, counts[key], parser.completed_parts, parser.part_limit_reached, len(parser._part_body)))

    def on_live(key: str, digest: bytes, details: CIDDetails) -> None:
        assert type(digest) is bytes and len(digest) == 16
        assert isinstance(details, CIDDetails)
        live_events.append((key, digest, details))
        trace.append(("live", key, counts[key], parser.completed_parts, parser.part_limit_reached, len(parser._part_body)))

    parser = MultipartStreamParser(
        "b",
        counts,
        max_parts=5,
        on_message=on_message,
        on_live=on_live,
    )
    raw = _stream(
        [
            _part(hb_json, boundary="b"),
            _part(tamper_json, boundary="b", content_length=len(tamper_json)),
            _part(tamper_json, boundary="b"),  # byte-identical body, boundary-framed
            _part(tamper_json_diff, boundary="b"),
            _part(arm_xml, boundary="b", content_type="application/xml"),
            _part(tamper_json, boundary="b"),  # past max_parts=5
        ],
        boundary="b",
    )
    for i in range(0, len(raw), 7):
        parser.feed(raw[i : i + 7])
    parser.finish()

    assert parser.part_limit_reached is True
    assert parser.completed_parts == 5
    # Single pass: 4 JSON + 1 XML; BLAKE2s only on the 4 eligible records (never heartbeat or post-limit).
    assert json_calls == 4
    assert xml_calls == 1
    assert blake_calls == 4
    assert [k for k, _, _ in live_events] == [
        "cid_zone_alarm_tamper",
        "cid_zone_alarm_tamper",
        "cid_zone_alarm_tamper",
        "cid_arm_and_disarm",
    ]
    assert [det for _, _, det in live_events] == [
        CIDDetails(zone_id=1),
        CIDDetails(zone_id=1),
        CIDDetails(zone_id=2),
        CIDDetails(),
    ]
    # Byte-identical bodies in same parser match; differing body differs.
    assert live_events[0][1] == live_events[1][1]
    assert live_events[0][1] != live_events[2][1]
    assert live_events[0][1] != live_events[3][1]
    # Callback order & cleared buffers preserved.
    assert trace == [
        ("msg", "heartbeat_videoloss_inactive", 1, 1, False, 0),
        ("msg", "cid_zone_alarm_tamper", 1, 2, False, 0),
        ("live", "cid_zone_alarm_tamper", 1, 2, False, 0),
        ("msg", "cid_zone_alarm_tamper", 2, 3, False, 0),
        ("live", "cid_zone_alarm_tamper", 2, 3, False, 0),
        ("msg", "cid_zone_alarm_tamper", 3, 4, False, 0),
        ("live", "cid_zone_alarm_tamper", 3, 4, False, 0),
        ("msg", "cid_arm_and_disarm", 1, 5, True, 0),
        ("live", "cid_arm_and_disarm", 1, 5, True, 0),
    ]

    # Separate parser instance uses a distinct per-parser random key.
    other_live: list[tuple[str, bytes, CIDDetails]] = []
    parser2 = MultipartStreamParser(
        "b",
        _fresh_counts(),
        on_live=lambda k, d, det: other_live.append((k, d, det)),
    )
    parser2.feed(_stream([_part(tamper_json, boundary="b")], boundary="b"))
    parser2.finish()
    assert len(other_live) == 1
    assert other_live[0][0] == "cid_zone_alarm_tamper"
    assert other_live[0][1] != live_events[0][1]
    assert other_live[0][2] == CIDDetails(zone_id=1)


def test_on_live_excludes_ineligible_records_and_withholds_canaries() -> None:
    ineligible_parts = [
        _part(b'{"eventType":"videoloss","eventState":"inactive"}', boundary="b"),
        _part(b'{"eventType":"heartBeat","eventState":"active"}', boundary="b"),
        _part(
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "inactive",
                    "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103},
                }
            ).encode(),
            boundary="b",
        ),
        _part(
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>inactive</eventState>"
                b"<CIDEvent><type>armAndDisarm</type></CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            boundary="b",
            content_type="application/xml",
        ),
        _part(
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "active",
                    "CIDEvent": {"type": "unknownCidType"},
                }
            ).encode(),
            boundary="b",
        ),
        _part(
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "active",
                    "CIDEvent": {"type": "zoneAlarmTamper"},
                    "cidEvent": {"type": "armAndDisarm"},
                }
            ).encode(),
            boundary="b",
        ),
        _part(
            json.dumps({"eventType": "cidEvent", "eventState": "active", "CIDEvent": "bad"}).encode(),
            boundary="b",
        ),
        _part(
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent><type>zoneAlarmTamper</type><type>armAndDisarm</type></CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            boundary="b",
            content_type="application/xml",
        ),
        _part(
            json.dumps(
                {"eventType": "cidEvent", "CIDEvent": {"type": "zoneAlarmTamper"}}
            ).encode(),
            boundary="b",
        ),
        _part(b'{"eventType":"PIR","eventState":"active"}', boundary="b"),
        _part(b'{"eventType":"cidEvent","eventType":"cidEvent","eventState":"active"}', boundary="b"),
        _part(b"{bad json", boundary="b"),
        _part(
            b'<!DOCTYPE x><EventNotificationAlert><eventType>cidEvent</eventType>'
            b'<eventState>active</eventState><CIDEvent><type>zoneAlarmTamper</type></CIDEvent></EventNotificationAlert>',
            boundary="b",
            content_type="application/xml",
        ),
        _part(b"\xff\xd8\xff\xe0jpeg", boundary="b", content_type="image/jpeg"),
    ]
    # Also append an incomplete active tamper frame at EOF (no closing boundary).
    incomplete_tail = (
        b"--b\r\nContent-Type: application/json\r\n\r\n"
        b'{"eventType":"cidEvent","eventState":"active","CIDEvent":{"type":"zoneAlarmTamper"}}'
    )
    live: list[tuple[str, bytes, CIDDetails]] = []
    counts = _fresh_counts()
    parser = MultipartStreamParser(
        "b",
        counts,
        on_live=lambda k, d, det: live.append((k, d, det)),
    )
    parser.feed(b"".join(ineligible_parts) + incomplete_tail)
    parser.finish()
    assert live == []
    assert counts["cid_zone_alarm_tamper"] == 0
    assert counts["cid_arm_and_disarm"] == 0

    # Privacy: active eligible record with sensitive fields exposes only key + 16-byte opaque digest + empty details.
    canaries = ("CANARY_IP_192", "CANARY_MAC_AA", "CANARY_ZONE_FRONT", "CANARY_USER_BOB")
    canary_body = json.dumps(
        {
            "ipAddress": "CANARY_IP_192",
            "macAddress": "CANARY_MAC_AA",
            "userName": "CANARY_USER_BOB",
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper", "zone": "CANARY_ZONE_FRONT", "code": 1103},
        }
    ).encode()
    live_canary: list[tuple[str, bytes, CIDDetails]] = []
    p_priv = MultipartStreamParser(
        "b",
        _fresh_counts(),
        on_live=lambda k, d, det: live_canary.append((k, d, det)),
    )
    p_priv.feed(_stream([_part(canary_body, boundary="b")], boundary="b"))
    p_priv.finish()
    assert len(live_canary) == 1
    assert live_canary[0][0] == "cid_zone_alarm_tamper"
    assert type(live_canary[0][1]) is bytes and len(live_canary[0][1]) == 16
    assert live_canary[0][2] == CIDDetails()
    for canary in canaries:
        assert canary.encode() not in live_canary[0][1]
        assert canary not in repr(live_canary)
    assert len(p_priv._buf) == 0 and len(p_priv._part_body) == 0 and p_priv._part_media == ""


def _observe_live_single(
    media_type: str | None,
    body: bytes,
    *,
    chunk_size: int | None = None,
) -> tuple[dict[str, int], list[tuple[str, frozenset[str]]], list[tuple[str, bytes, CIDDetails]]]:
    counts = _fresh_counts()
    messages: list[tuple[str, frozenset[str]]] = []
    live: list[tuple[str, bytes, CIDDetails]] = []
    parser = MultipartStreamParser(
        "boundary",
        counts,
        on_message=lambda key, flags: messages.append((key, flags)),
        on_live=lambda key, digest, details: live.append((key, digest, details)),
    )
    raw = _stream([_part(body, boundary="boundary", content_type=media_type)], boundary="boundary")
    if chunk_size is None:
        parser.feed(raw)
    else:
        for idx in range(0, len(raw), chunk_size):
            parser.feed(raw[idx : idx + chunk_size])
    parser.finish()
    return counts, messages, live


def test_on_live_cid_details_json_and_xml_namespaces_and_variants() -> None:
    # 1) JSON variants (plain, lowercase cidEvent, wrapped EventNotificationAlert, single-item array)
    tamper_plain = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper", "code": 3401, "zone": 0, "system": "00"},
        }
    ).encode()
    tamper_wrapped = json.dumps(
        {
            "EventNotificationAlert": {
                "eventType": "cidEvent",
                "eventState": "active",
                "cidEvent": {"type": "zoneAlarmTamper", "zone": "00012", "system": 65535},
            }
        }
    ).encode()
    arm_array = json.dumps(
        [
            {
                "eventType": "cidEvent",
                "eventState": "active",
                "CIDEvent": {
                    "type": "armAndDisarm",
                    "code": 3401,
                    "standardCIDcode": "3401",
                    "zone": 7,
                    "system": 2,
                },
            }
        ]
    ).encode()
    arm_std_only = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "cidEvent": {
                "type": "armAndDisarm",
                "standardCIDcode": "3441",
                "system": "003",
            },
        }
    ).encode()

    # 2) XML variants (default xmlns, prefixed namespace, UTF-16)
    tamper_xml_ns = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<EventNotificationAlert version="2.0" xmlns="http://www.isapi.org/ver20/XMLSchema">'
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<CIDEvent><type>zoneAlarmTamper</type><zone>000</zone><system>01</system><code>1103</code></CIDEvent>"
        b"</EventNotificationAlert>"
    )
    arm_xml_prefixed = (
        b'<ns:EventNotificationAlert xmlns:ns="http://www.hikvision.com/ver20/XMLSchema">'
        b"<ns:eventType>cidEvent</ns:eventType><ns:eventState>active</ns:eventState>"
        b"<ns:cidEvent>"
        b"<ns:type>armAndDisarm</ns:type><ns:code>1403</ns:code>"
        b"<ns:standardCIDcode>1403</ns:standardCIDcode><ns:system>4</ns:system><ns:zone>9</ns:zone>"
        b"</ns:cidEvent>"
        b"</ns:EventNotificationAlert>"
    )
    arm_xml_utf16 = (
        "<EventNotificationAlert>"
        "<eventType>cidEvent</eventType><eventState>active</eventState>"
        "<CIDEvent><type>armAndDisarm</type><standardCIDcode>3403</standardCIDcode><system>0</system></CIDEvent>"
        "</EventNotificationAlert>"
    ).encode("utf-16")

    cases = [
        ("application/json", tamper_plain, "cid_zone_alarm_tamper", CIDDetails(zone_id=0, area_id=0)),
        ("application/json", tamper_wrapped, "cid_zone_alarm_tamper", CIDDetails(zone_id=12, area_id=65535)),
        (
            "application/json",
            arm_array,
            "cid_arm_and_disarm",
            CIDDetails(zone_id=None, area_id=2, direction="arm", arming_mode="away"),
        ),
        (
            "application/json",
            arm_std_only,
            "cid_arm_and_disarm",
            CIDDetails(zone_id=None, area_id=3, direction="arm", arming_mode="stay"),
        ),
        ("application/xml", tamper_xml_ns, "cid_zone_alarm_tamper", CIDDetails(zone_id=0, area_id=1)),
        (
            "application/xml",
            arm_xml_prefixed,
            "cid_arm_and_disarm",
            CIDDetails(zone_id=None, area_id=4, direction="disarm", arming_mode="automatic"),
        ),
        (
            "application/xml",
            arm_xml_utf16,
            "cid_arm_and_disarm",
            CIDDetails(zone_id=None, area_id=0, direction="arm", arming_mode="automatic"),
        ),
    ]

    for media, body, expected_key, expected_details in cases:
        counts, messages, live = _observe_live_single(media, body, chunk_size=11)
        assert counts[expected_key] == 1
        assert len(messages) == 1 and messages[0][0] == expected_key
        assert messages[0][1] <= set(MESSAGE_SHAPE_FLAGS)
        assert len(live) == 1
        assert live[0][0] == expected_key
        assert live[0][2] == expected_details

    # standardCIDcode must NOT alter on_message shape flags (backward compatibility).
    _, msgs_std, live_std = _observe_live_single("application/json", arm_std_only)
    assert msgs_std == [
        ("cid_arm_and_disarm", frozenset({"container", "lowercase", "type", "arm_and_disarm", "system"}))
    ]
    assert live_std[0][2] == CIDDetails(area_id=3, direction="arm", arming_mode="stay")


def test_on_live_cid_details_true_negatives_ambiguity_and_category_preservation() -> None:
    # Outer fields, deeper descendants, XML attributes, duplicate XML fields, and code conflicts
    # must never be guessed or leaked, while preserving the original category and valid siblings.
    cases = [
        # Outer-level zone/system/code ignored; nested object ignored.
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "active",
                    "zone": 5,
                    "system": 2,
                    "code": 3401,
                    "CIDEvent": {
                        "type": "zoneAlarmTamper",
                        "nested": {"zone": 6, "system": 3},
                    },
                }
            ).encode(),
            "cid_zone_alarm_tamper",
            CIDDetails(),
        ),
        # XML attributes and deeper nested elements ignored.
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b'<zone>5</zone><system>2</system>'
                b'<CIDEvent zone="1" system="2">'
                b"<type>zoneAlarmTamper</type>"
                b"<inner><zone>7</zone><system>8</system></inner>"
                b"</CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_zone_alarm_tamper",
            CIDDetails(),
        ),
        # Duplicate XML <zone> suppresses zone_id only, preserving category and valid <system>.
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent>"
                b"<type>zoneAlarmTamper</type><zone>1</zone><zone>1</zone><system>3</system>"
                b"</CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_zone_alarm_tamper",
            CIDDetails(zone_id=None, area_id=3),
        ),
        # Duplicate XML <zone> across different namespace prefixes still rejected.
        (
            "application/xml",
            (
                b'<EventNotificationAlert xmlns:a="urn:a" xmlns:b="urn:b">'
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent>"
                b"<type>zoneAlarmTamper</type><a:zone>1</a:zone><b:zone>2</b:zone><system>4</system>"
                b"</CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_zone_alarm_tamper",
            CIDDetails(zone_id=None, area_id=4),
        ),
        # Duplicate XML <code> suppresses direction even when <standardCIDcode> is valid, keeping area_id.
        (
            "application/xml",
            (
                b"<EventNotificationAlert>"
                b"<eventType>cidEvent</eventType><eventState>active</eventState>"
                b"<CIDEvent>"
                b"<type>armAndDisarm</type><code>3401</code><code>3401</code>"
                b"<standardCIDcode>3401</standardCIDcode><system>2</system>"
                b"</CIDEvent>"
                b"</EventNotificationAlert>"
            ),
            "cid_arm_and_disarm",
            CIDDetails(area_id=2),
        ),
        # Conflicting code vs standardCIDcode suppresses direction/arming_mode, keeping category & area_id.
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "active",
                    "CIDEvent": {
                        "type": "armAndDisarm",
                        "code": 3401,
                        "standardCIDcode": 1401,
                        "system": 1,
                    },
                }
            ).encode(),
            "cid_arm_and_disarm",
            CIDDetails(area_id=1),
        ),
        # Malformed standardCIDcode alongside valid code suppresses direction.
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "active",
                    "CIDEvent": {
                        "type": "armAndDisarm",
                        "code": 1401,
                        "standardCIDcode": None,
                        "system": 1,
                    },
                }
            ).encode(),
            "cid_arm_and_disarm",
            CIDDetails(area_id=1),
        ),
        # No heuristics from non-code fields on armAndDisarm.
        (
            "application/json",
            json.dumps(
                {
                    "eventType": "cidEvent",
                    "eventState": "active",
                    "eventDescription": "disarm user 1",
                    "CIDEvent": {
                        "type": "armAndDisarm",
                        "action": "arm",
                        "mode": "away",
                        "status": "disarm",
                        "userName": "admin",
                    },
                }
            ).encode(),
            "cid_arm_and_disarm",
            CIDDetails(),
        ),
    ]

    for media, body, expected_key, expected_details in cases:
        counts, _, live = _observe_live_single(media, body)
        assert counts[expected_key] == 1
        assert len(live) == 1
        assert live[0][0] == expected_key
        assert live[0][2] == expected_details

    # Inactive cidEvent carrying full Appendix G codes never triggers on_live.
    inactive_arm = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "inactive",
            "CIDEvent": {"type": "armAndDisarm", "code": 3401, "standardCIDcode": 3401, "system": 1},
        }
    ).encode()
    counts_in, _, live_in = _observe_live_single("application/json", inactive_arm)
    assert counts_in["cid_inactive"] == 1
    assert live_in == []
