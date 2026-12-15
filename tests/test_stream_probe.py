"""Synthetic offline tests for isolated alertStream HTTP observation."""

from __future__ import annotations

import asyncio
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import logging
import sys
from typing import Any
from unittest.mock import patch

import aiohttp
from multidict import CIMultiDict
import pytest
import yarl

from custom_components.hikvision_axpro import cid_details, stream_parser, stream_probe
from custom_components.hikvision_axpro.stream_probe import (
    ALERT_STREAM_PATH,
    CIDDetails,
    COUNT_KEYS,
    OUTCOMES,
    observe_stream,
)


def _fresh_counts() -> dict[str, int]:
    return dict.fromkeys(COUNT_KEYS, 0)


class _StrictClient:
    """Test double matching pinned hikaxpro 2.3.1 attributes without network."""

    def __init__(
        self,
        host: Any = "192.0.2.10",
        cookie: Any = "WebSession=canarycookiepriv8k",
        user_level: Any = 1,
    ) -> None:
        self.host = host
        self._cookie = cookie
        self.user_level = user_level
        self.methods_called: list[str] = []

    def connect(self) -> bool:
        self.methods_called.append("connect")
        raise AssertionError("observe_stream must never call client.connect()")

    def make_request(self, *args: Any, **kwargs: Any) -> Any:
        self.methods_called.append("make_request")
        raise AssertionError("observe_stream must never call client.make_request()")


class _FakeStreamReader:
    """Async chunked stream reader supporting delays, errors, and cancellation."""

    def __init__(self, items: list[Any]) -> None:
        self._items = list(items)
        self.read_calls: list[int] = []

    async def read(self, n: int = -1) -> bytes:
        self.read_calls.append(n)
        if not self._items:
            return b""
        item = self._items.pop(0)
        if callable(item):
            item = item()
        if asyncio.iscoroutine(item):
            item = await item
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        headers: dict[str, str] | CIMultiDict | None = None,
        chunks: list[Any] | None = None,
    ) -> None:
        self.status = status
        self.headers = (
            headers
            if headers is not None
            else CIMultiDict({"Content-Type": 'multipart/mixed; boundary="MIME_boundary"'})
        )
        self.content = _FakeStreamReader(chunks or [])
        self.closed = False
        self.aexited = False

    def close(self) -> None:
        self.closed = True


class _FakeRequestCM:
    def __init__(self, response_or_exc: Any, *, delay: float = 0.0) -> None:
        self._response_or_exc = response_or_exc
        self._delay = delay
        self.aenter_called = False
        self.aexit_called = False

    async def __aenter__(self) -> _FakeResponse:
        self.aenter_called = True
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        item = self._response_or_exc
        if callable(item):
            item = item()
        if asyncio.iscoroutine(item):
            item = await item
        if isinstance(item, BaseException):
            raise item
        return item

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.aexit_called = True
        if isinstance(self._response_or_exc, _FakeResponse):
            self._response_or_exc.aexited = True


class _FakeSessionFactory:
    """Captures ClientSession creation args and GET call args without sockets."""

    def __init__(self, request_cm: _FakeRequestCM) -> None:
        self._request_cm = request_cm
        self.created_sessions: list[dict[str, Any]] = []
        self.get_calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> Any:
        record: dict[str, Any] = {
            "init_kwargs": kwargs,
            "closed": False,
            "retry_connection": True,
        }
        self.created_sessions.append(record)
        factory = self

        class _Session:
            def __init__(self) -> None:
                self._retry_connection = True

            async def __aenter__(self) -> "_Session":
                return self

            async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
                record["retry_connection"] = self._retry_connection
                record["closed"] = True
                connector = kwargs.get("connector")
                if connector is not None:
                    await connector.close()

            def get(self, url: Any, **get_kwargs: Any) -> _FakeRequestCM:
                record["retry_connection"] = self._retry_connection
                factory.get_calls.append({"url": url, "kwargs": get_kwargs})
                return factory._request_cm

        return _Session()


def _multipart_msg(payload: bytes, *, boundary: str = "MIME_boundary", ctype: str = "application/json") -> bytes:
    return (
        f"--{boundary}\r\n"
        f"Content-Type: {ctype}\r\n"
        f"Content-Length: {len(payload)}\r\n\r\n"
    ).encode("ascii") + payload + b"\r\n"


def test_public_exports_and_no_logging_imports() -> None:
    assert isinstance(COUNT_KEYS, tuple)
    assert COUNT_KEYS == stream_parser.COUNT_KEYS
    assert set(OUTCOMES) == {
        "complete",
        "time_limit",
        "size_limit",
        "part_limit",
        "timeout",
        "auth_required",
        "http_error",
        "unsupported",
        "invalid",
        "connection_error",
    }
    assert CIDDetails is stream_parser.CIDDetails
    assert "logging" not in vars(cid_details)
    assert "logging" not in vars(stream_probe)
    assert "logging" not in vars(stream_parser)


@pytest.mark.parametrize(
    "bad_host",
    [
        None,
        "",
        123,
        "http://192.0.2.10",
        "https://192.0.2.10",
        "192.0.2.10/ISAPI",
        "192.0.2.10/",
        "192.0.2.10\\path",
        "user:pass@192.0.2.10",
        "user@192.0.2.10",
        "192.0.2.10?format=json",
        "192.0.2.10#frag",
        "192.0.2.10:0",
        "192.0.2.10:080",
        "192.0.2.10:65536",
        "192.0.2.10:",
        "192.0.2.10:abc",
        "::1",
        "[fe80::1%eth0]",
        "[not-an-ipv6]",
        "192.0.2",
        "999.999.999.999",
        "2130706433",
        " 192.0.2.10",
        "192.0.2.10 ",
        "192.0.2.10\r\nEvil: 1",
        "192.0.2.10%2f",
        "-bad.invalid",
        "bad-.invalid",
        "a..b.invalid",
        "exämple.invalid",
    ],
)
def test_strict_host_rejects_invalid_authorities_before_session(bad_host: Any) -> None:
    counts = _fresh_counts()
    client = _StrictClient(host=bad_host)

    def _fail_session(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("ClientSession must not be opened for invalid host")

    with patch.object(aiohttp, "ClientSession", side_effect=_fail_session):
        outcome = asyncio.run(observe_stream(client, counts))

    assert outcome == "invalid"
    assert sum(counts.values()) == 0
    assert client.methods_called == []


@pytest.mark.parametrize(
    ("valid_host", "expected_url"),
    [
        ("192.0.2.10", f"http://192.0.2.10{ALERT_STREAM_PATH}"),
        ("192.0.2.10:8080", f"http://192.0.2.10:8080{ALERT_STREAM_PATH}"),
        ("panel-1.invalid", f"http://panel-1.invalid{ALERT_STREAM_PATH}"),
        ("[::1]", f"http://[::1]{ALERT_STREAM_PATH}"),
        ("[2001:db8::1]:8080", f"http://[2001:db8::1]:8080{ALERT_STREAM_PATH}"),
    ],
)
def test_strict_host_accepts_valid_authorities(valid_host: str, expected_url: str) -> None:
    resp = _FakeResponse(chunks=[b"--MIME_boundary--\r\n"])
    factory = _FakeSessionFactory(_FakeRequestCM(resp))
    client = _StrictClient(host=valid_host, user_level=1)
    counts = _fresh_counts()

    with patch.object(aiohttp, "ClientSession", side_effect=factory):
        outcome = asyncio.run(observe_stream(client, counts))

    assert outcome == "complete"
    assert len(factory.get_calls) == 1
    sent_url = factory.get_calls[0]["url"]
    assert isinstance(sent_url, yarl.URL)
    assert str(sent_url) == expected_url
    assert sent_url.raw_query_string == ""
    assert sent_url.raw_fragment == ""
    assert resp.closed is True
    assert factory.created_sessions[0]["closed"] is True


def test_client_credential_validation_and_user_level_headers() -> None:
    def _fail_session(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("ClientSession must not be opened")

    with patch.object(aiohttp, "ClientSession", side_effect=_fail_session):
        assert asyncio.run(observe_stream(None, _fresh_counts())) == "invalid"
        assert asyncio.run(observe_stream(_StrictClient(), None)) == "invalid"  # type: ignore[arg-type]
        assert asyncio.run(observe_stream(_StrictClient(cookie=None), _fresh_counts())) == "auth_required"
        assert asyncio.run(observe_stream(_StrictClient(cookie=""), _fresh_counts())) == "auth_required"
        assert asyncio.run(observe_stream(_StrictClient(cookie="   "), _fresh_counts())) == "auth_required"
        assert asyncio.run(observe_stream(_StrictClient(cookie="WebSession=a\r\nX: 1"), _fresh_counts())) == "invalid"
        assert asyncio.run(observe_stream(_StrictClient(cookie=123), _fresh_counts())) == "invalid"
        assert asyncio.run(observe_stream(_StrictClient(user_level=True), _fresh_counts())) == "invalid"
        assert asyncio.run(observe_stream(_StrictClient(user_level=-1), _fresh_counts())) == "invalid"
        assert asyncio.run(observe_stream(_StrictClient(user_level="1\r\nX: 1"), _fresh_counts())) == "invalid"

    # user_level=None omits X-Userlevel; user_level=0 includes X-Userlevel: 0.
    for level, expect_header in ((None, None), (0, "0"), (1, "1")):
        resp = _FakeResponse(chunks=[b"--MIME_boundary--\r\n"])
        factory = _FakeSessionFactory(_FakeRequestCM(resp))
        client = _StrictClient(user_level=level)
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            outcome = asyncio.run(observe_stream(client, _fresh_counts()))
        assert outcome == "complete"
        sent_headers = factory.get_calls[0]["kwargs"]["headers"]
        assert sent_headers["Cookie"] == client._cookie
        assert sent_headers["Accept-Encoding"] == "identity"
        assert sent_headers["Connection"] == "close"
        if expect_header is None:
            assert "X-Userlevel" not in sent_headers
        else:
            assert sent_headers["X-Userlevel"] == expect_header
        # Client must never be mutated.
        assert client.host == "192.0.2.10"
        assert client._cookie == "WebSession=canarycookiepriv8k"
        assert client.user_level == level
        assert client.methods_called == []


def test_session_isolation_flags_and_real_aiohttp_no_transparent_retry() -> None:
    # 1) Verify all isolation flags passed to ClientSession / TCPConnector / get().
    resp = _FakeResponse(chunks=[b"--MIME_boundary--\r\n"])
    factory = _FakeSessionFactory(_FakeRequestCM(resp))
    client = _StrictClient()

    with patch.object(aiohttp, "ClientSession", side_effect=factory):
        outcome = asyncio.run(observe_stream(client, _fresh_counts()))

    assert outcome == "complete"
    assert len(factory.created_sessions) == 1
    session_rec = factory.created_sessions[0]
    init_kwargs = session_rec["init_kwargs"]
    assert init_kwargs["trust_env"] is False
    assert init_kwargs["auto_decompress"] is False
    assert init_kwargs["connector_owner"] is True
    assert isinstance(init_kwargs["cookie_jar"], aiohttp.DummyCookieJar)
    assert isinstance(init_kwargs["connector"], aiohttp.TCPConnector)
    assert init_kwargs["connector"].force_close is True
    assert session_rec["retry_connection"] is False
    assert session_rec["closed"] is True

    get_kwargs = factory.get_calls[0]["kwargs"]
    assert get_kwargs["allow_redirects"] is False
    assert get_kwargs["max_redirects"] == 0
    assert get_kwargs["auto_decompress"] is False
    assert get_kwargs["proxy"] is None

    # 2) Exercise REAL aiohttp.ClientSession._request with a fake BaseConnector
    #    raising ServerDisconnectedError on connect/send to prove RFC 9112
    #    transparent retry is genuinely disabled (exact 1 attempt, zero sockets).
    attempts = 0

    class _DisconnectConnector(aiohttp.BaseConnector):
        async def _create_connection(self, req: Any, traces: Any, timeout: Any) -> Any:
            nonlocal attempts
            attempts += 1
            raise aiohttp.ServerDisconnectedError("simulated drop")

    async def _run_real_aiohttp_retry_check() -> str:
        with patch.object(
            aiohttp,
            "TCPConnector",
            side_effect=lambda **kwargs: _DisconnectConnector(force_close=True, limit=1),
        ):
            return await observe_stream(_StrictClient(), _fresh_counts())

    outcome2 = asyncio.run(_run_real_aiohttp_retry_check())
    assert outcome2 == "connection_error"
    assert attempts == 1


def test_http_statuses_redirects_and_unsupported_responses() -> None:
    # 401 / 403 -> auth_required (no re-auth)
    for status in (401, 403):
        resp = _FakeResponse(status=status)
        factory = _FakeSessionFactory(_FakeRequestCM(resp))
        client = _StrictClient()
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            assert asyncio.run(observe_stream(client, _fresh_counts())) == "auth_required"
        assert resp.closed is True
        assert client.methods_called == []

    # 302 redirect (never followed), 404, 500 -> http_error
    for status in (301, 302, 404, 500, 503):
        resp = _FakeResponse(
            status=status,
            headers=CIMultiDict({"Location": "http://other.invalid/redirect"}),
        )
        factory = _FakeSessionFactory(_FakeRequestCM(resp))
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            assert asyncio.run(observe_stream(_StrictClient(), _fresh_counts())) == "http_error"
        assert len(factory.get_calls) == 1
        assert resp.closed is True

    # Unsupported Content-Type or Content-Encoding
    bad_headers_list = [
        CIMultiDict({}),
        CIMultiDict({"Content-Type": "application/xml"}),
        CIMultiDict({"Content-Type": "text/html"}),
        CIMultiDict({"Content-Type": "multipart/mixed"}),
        CIMultiDict({"Content-Type": 'multipart/mixed; boundary=""'}),
        CIMultiDict(
            [
                ("Content-Type", "multipart/mixed; boundary=a"),
                ("Content-Type", "multipart/mixed; boundary=b"),
            ]
        ),
        CIMultiDict(
            {
                "Content-Type": "multipart/mixed; boundary=a",
                "Content-Encoding": "gzip",
            }
        ),
        CIMultiDict(
            {
                "Content-Type": "multipart/mixed; boundary=a",
                "Content-Encoding": "identity, br",
            }
        ),
    ]
    for headers in bad_headers_list:
        resp = _FakeResponse(status=200, headers=headers)
        factory = _FakeSessionFactory(_FakeRequestCM(resp))
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            assert asyncio.run(observe_stream(_StrictClient(), _fresh_counts())) == "unsupported"
        assert resp.closed is True


def test_complete_eof_and_full_message_counts() -> None:
    hb1 = json.dumps({"eventType": "videoloss", "eventState": "inactive"}).encode()
    hb2 = (
        b"<EventNotificationAlert><eventType>heartBeat</eventType>"
        b"<eventState>active</eventState></EventNotificationAlert>"
    )
    tamper = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103, "zone": 2},
        }
    ).encode()
    arm = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "armAndDisarm"},
        }
    ).encode()
    cid_inactive = json.dumps({"eventType": "cidEvent", "eventState": "inactive"}).encode()
    pir = json.dumps({"eventType": "PIR", "eventState": "active"}).encode()
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00\x01" * 20

    body = (
        _multipart_msg(hb1)
        + _multipart_msg(hb2, ctype="application/xml")
        + _multipart_msg(tamper)
        + _multipart_msg(arm)
        + _multipart_msg(cid_inactive)
        + _multipart_msg(pir)
        + _multipart_msg(jpeg, ctype="image/jpeg")
        # Trailing incomplete frame at clean EOF must NOT be counted.
        + b'--MIME_boundary\r\nContent-Type: application/json\r\n\r\n{"eventType":"cidEvent","eventState":"active"'
    )
    # Split into awkward 11-byte TCP chunks; server closes cleanly with EOF (no --boundary--).
    chunks = [body[i : i + 11] for i in range(0, len(body), 11)]
    headers = CIMultiDict(
        {
            "Content-Type": 'multipart/mixed; boundary="MIME_boundary"',
            "Content-Encoding": "identity",
            "Set-Cookie": "WebSession=must_not_be_stored",
        }
    )
    resp = _FakeResponse(status=200, headers=headers, chunks=chunks)
    factory = _FakeSessionFactory(_FakeRequestCM(resp))
    client = _StrictClient()
    counts = _fresh_counts()

    with patch.object(aiohttp, "ClientSession", side_effect=factory):
        outcome = asyncio.run(observe_stream(client, counts))

    assert outcome == "complete"
    assert resp.closed is True
    assert client._cookie == "WebSession=canarycookiepriv8k"
    assert counts == {
        "heartbeat_videoloss_inactive": 1,
        "heartbeat_active": 1,
        "cid_zone_alarm_tamper": 1,
        "cid_arm_and_disarm": 1,
        "cid_active_other": 0,
        "cid_inactive": 1,
        "other_messages": 1,
    }


def test_size_limit_and_part_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    hb = b'{"eventType":"videoloss","eventState":"inactive"}'
    one_part = _multipart_msg(hb)

    # Size limit: 2 complete parts fit, 3rd part exceeds cap -> size_limit, only 2 counted.
    monkeypatch.setattr(stream_probe, "MAX_BYTES", len(one_part) * 2 + 15)
    resp = _FakeResponse(chunks=[one_part * 4])
    factory = _FakeSessionFactory(_FakeRequestCM(resp))
    counts = _fresh_counts()
    with patch.object(aiohttp, "ClientSession", side_effect=factory):
        outcome = asyncio.run(observe_stream(_StrictClient(), counts))
    assert outcome == "size_limit"
    assert counts["heartbeat_videoloss_inactive"] == 2
    assert resp.closed is True

    # Part limit: 256 complete parts -> part_limit, exact 256 counted.
    monkeypatch.setattr(stream_probe, "MAX_BYTES", 8 * 1024 * 1024)
    monkeypatch.setattr(stream_probe, "MAX_PARTS", 256)
    resp2 = _FakeResponse(chunks=[one_part * 270])
    factory2 = _FakeSessionFactory(_FakeRequestCM(resp2))
    counts2 = _fresh_counts()
    with patch.object(aiohttp, "ClientSession", side_effect=factory2):
        outcome2 = asyncio.run(observe_stream(_StrictClient(), counts2))
    assert outcome2 == "part_limit"
    assert counts2["heartbeat_videoloss_inactive"] == 256
    assert resp2.closed is True


def test_time_limit_vs_connect_and_idle_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    hb = _multipart_msg(b'{"eventType":"videoloss","eventState":"inactive"}')

    # 1) Total deadline (120s -> patched to 0.06s) expires while stream is alive -> time_limit.
    monkeypatch.setattr(stream_probe, "MAX_DURATION_SECONDS", 0.06)
    monkeypatch.setattr(stream_probe, "CONNECT_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(stream_probe, "IDLE_READ_TIMEOUT_SECONDS", 1.0)

    async def _slow_chunk() -> bytes:
        await asyncio.sleep(0.025)
        return hb

    resp_tl = _FakeResponse(chunks=[_slow_chunk, _slow_chunk, _slow_chunk, _slow_chunk, _slow_chunk])
    factory_tl = _FakeSessionFactory(_FakeRequestCM(resp_tl))
    counts_tl = _fresh_counts()
    with patch.object(aiohttp, "ClientSession", side_effect=factory_tl):
        outcome_tl = asyncio.run(observe_stream(_StrictClient(), counts_tl))
    assert outcome_tl == "time_limit"
    assert counts_tl["heartbeat_videoloss_inactive"] >= 1
    assert resp_tl.closed is True
    assert factory_tl.created_sessions[0]["closed"] is True

    # 2) Idle read timeout expires before total deadline -> timeout.
    monkeypatch.setattr(stream_probe, "MAX_DURATION_SECONDS", 1.0)
    monkeypatch.setattr(stream_probe, "IDLE_READ_TIMEOUT_SECONDS", 0.04)

    async def _stall() -> bytes:
        await asyncio.sleep(0.5)
        return hb

    resp_idle = _FakeResponse(chunks=[hb, _stall])
    factory_idle = _FakeSessionFactory(_FakeRequestCM(resp_idle))
    counts_idle = _fresh_counts()
    with patch.object(aiohttp, "ClientSession", side_effect=factory_idle):
        outcome_idle = asyncio.run(observe_stream(_StrictClient(), counts_idle))
    assert outcome_idle == "timeout"
    assert counts_idle["heartbeat_videoloss_inactive"] == 1
    assert resp_idle.closed is True

    # 3) Connect timeout expires before total deadline -> timeout.
    monkeypatch.setattr(stream_probe, "CONNECT_TIMEOUT_SECONDS", 0.04)
    resp_conn = _FakeResponse(chunks=[])
    factory_conn = _FakeSessionFactory(_FakeRequestCM(resp_conn, delay=0.5))
    with patch.object(aiohttp, "ClientSession", side_effect=factory_conn):
        outcome_conn = asyncio.run(observe_stream(_StrictClient(), _fresh_counts()))
    assert outcome_conn == "timeout"
    assert factory_conn.created_sessions[0]["closed"] is True

    # 4) aiohttp's own ConnectionTimeoutError and SocketTimeoutError -> timeout.
    for exc in (aiohttp.ConnectionTimeoutError("conn"), aiohttp.SocketTimeoutError("read")):
        factory_aio = _FakeSessionFactory(_FakeRequestCM(exc))
        with patch.object(aiohttp, "ClientSession", side_effect=factory_aio):
            assert asyncio.run(observe_stream(_StrictClient(), _fresh_counts())) == "timeout"
        assert factory_aio.created_sessions[0]["closed"] is True


def test_connection_errors_and_cancellation_propagation() -> None:
    # Transport / payload errors -> connection_error
    for exc in (
        aiohttp.ServerDisconnectedError("drop"),
        aiohttp.ClientPayloadError("bad chunk"),
        ConnectionResetError("reset"),
    ):
        resp = _FakeResponse(chunks=[exc])
        factory = _FakeSessionFactory(_FakeRequestCM(resp))
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            outcome = asyncio.run(observe_stream(_StrictClient(), _fresh_counts()))
        assert outcome == "connection_error"
        assert resp.closed is True
        assert factory.created_sessions[0]["closed"] is True

    # External cancellation during connect propagates CancelledError and closes session.
    connect_started = asyncio.Event()

    async def _hang_connect() -> _FakeResponse:
        connect_started.set()
        await asyncio.sleep(10)
        return _FakeResponse()

    factory_connect_cancel = _FakeSessionFactory(_FakeRequestCM(_hang_connect))

    async def _run_connect_cancel() -> None:
        with patch.object(aiohttp, "ClientSession", side_effect=factory_connect_cancel):
            task = asyncio.create_task(observe_stream(_StrictClient(), _fresh_counts()))
            await connect_started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(_run_connect_cancel())
    assert factory_connect_cancel.created_sessions[0]["closed"] is True

    # External cancellation during read propagates CancelledError AND closes response & session.
    started = asyncio.Event()

    async def _block_forever() -> bytes:
        started.set()
        await asyncio.sleep(10)
        return b""

    resp_cancel = _FakeResponse(chunks=[_block_forever])
    factory_cancel = _FakeSessionFactory(_FakeRequestCM(resp_cancel))

    async def _run_cancel() -> None:
        with patch.object(aiohttp, "ClientSession", side_effect=factory_cancel):
            task = asyncio.create_task(observe_stream(_StrictClient(), _fresh_counts()))
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(_run_cancel())
    assert resp_cancel.closed is True
    assert resp_cancel.aexited is True
    assert factory_cancel.created_sessions[0]["closed"] is True


def test_real_hikaxpro_client_instance_is_accepted_and_never_mutated() -> None:
    import hikaxpro

    real_client = hikaxpro.HikAxPro(
        "192.0.2.25",
        "canaryuser",
        "canarypass",
        user_level=hikaxpro.USER_LEVEL_ADMIN_OPERATOR,
    )
    real_client._cookie = "WebSession=canarysession"
    hb = _multipart_msg(b'{"eventType":"heartBeat","eventState":"active"}')
    resp = _FakeResponse(chunks=[hb, b"--MIME_boundary--\r\n"])
    factory = _FakeSessionFactory(_FakeRequestCM(resp))
    counts = _fresh_counts()

    with patch.object(aiohttp, "ClientSession", side_effect=factory):
        outcome = asyncio.run(observe_stream(real_client, counts))

    assert outcome == "complete"
    assert counts["heartbeat_active"] == 1
    assert real_client.host == "192.0.2.25"
    assert real_client._cookie == "WebSession=canarysession"
    assert real_client.user_level == hikaxpro.USER_LEVEL_ADMIN_OPERATOR


def test_privacy_no_logs_no_stdout_no_canary_leakage(caplog: pytest.LogCaptureFixture) -> None:
    canaries = (
        "canaryhostpriv8k.invalid",
        "canarycookiepriv8k",
        "canaryboundpriv8k",
        "canarymacpriv8k",
        "canaryzonepriv8k",
        "canarytokpriv8k",
        "canarycidpriv8k",
        "canaryerrpriv8k",
    )
    payloads = [
        json.dumps(
            {
                "ipAddress": "192.0.2.99",
                "macAddress": "canarymacpriv8k",
                "channelName": "canaryzonepriv8k",
                "eventType": "cidEvent",
                "eventState": "active",
                "CIDEvent": {"type": "canarycidpriv8k", "zone": "canaryzonepriv8k"},
            }
        ).encode(),
        json.dumps(
            {
                "eventType": "canarytokpriv8k",
                "eventState": "active",
                "eventDescription": "canaryerrpriv8k",
            }
        ).encode(),
        b"<!DOCTYPE x><EventNotificationAlert><eventType>canarytokpriv8k</eventType></EventNotificationAlert>",
    ]
    raw = (
        b"".join(
            _multipart_msg(
                p,
                boundary="canaryboundpriv8k",
                ctype="application/xml" if p.startswith(b"<") else "application/json",
            )
            for p in payloads
        )
        + b"--canaryboundpriv8k--\r\n"
    )
    resp = _FakeResponse(
        status=200,
        headers=CIMultiDict(
            {
                "Content-Type": 'multipart/mixed; boundary="canaryboundpriv8k"',
                "X-Private": "canaryerrpriv8k",
            }
        ),
        chunks=[raw],
    )
    factory = _FakeSessionFactory(_FakeRequestCM(resp))
    client = _StrictClient(
        host="canaryhostpriv8k.invalid",
        cookie="WebSession=canarycookiepriv8k",
        user_level=1,
    )
    counts = _fresh_counts()

    out_buf = io.StringIO()
    err_buf = io.StringIO()

    async def _run_observed() -> tuple[str, str]:
        # Clear event-loop startup debug log ("Using selector: ...") before observing.
        caplog.clear()
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            ok_outcome = await observe_stream(client, counts)
        err_resp = _FakeResponse(chunks=[aiohttp.ServerDisconnectedError("canaryerrpriv8k")])
        err_factory = _FakeSessionFactory(_FakeRequestCM(err_resp))
        with patch.object(aiohttp, "ClientSession", side_effect=err_factory):
            err_outcome = await observe_stream(client, _fresh_counts())
        return ok_outcome, err_outcome

    with (
        caplog.at_level(logging.DEBUG),
        redirect_stdout(out_buf),
        redirect_stderr(err_buf),
    ):
        outcome, err_outcome = asyncio.run(_run_observed())

    assert outcome == "complete"
    assert err_outcome == "connection_error"
    assert counts["cid_active_other"] == 1
    assert counts["other_messages"] == 1
    assert set(counts.keys()) == set(COUNT_KEYS)
    assert all(type(v) is int for v in counts.values())

    assert caplog.records == []
    assert out_buf.getvalue() == ""
    assert err_buf.getvalue() == ""

    combined = (
        f"{outcome}\n{err_outcome}\n{counts!r}\n"
        f"{caplog.text}\n{out_buf.getvalue()}\n{err_buf.getvalue()}"
    )
    for canary in canaries:
        assert canary not in combined


def test_unrecognized_framing_at_eof_is_not_a_completed_sample():
    response = _FakeResponse(chunks=[_multipart_msg(b'{"eventType":"PIR"}', boundary="different")])
    factory = _FakeSessionFactory(_FakeRequestCM(response))
    counts = _fresh_counts()
    with patch.object(aiohttp, "ClientSession", side_effect=factory):
        assert asyncio.run(observe_stream(_StrictClient(), counts)) == "invalid"
    assert not any(counts.values())
    assert response.closed and len(factory.get_calls) == 1


def test_extended_observation_is_explicit_and_never_reconnects():
    assert stream_probe.MAX_DURATION_SECONDS == 120
    assert stream_probe.EXTENDED_DURATION_SECONDS == 900
    assert stream_probe.EXTENDED_MAX_PARTS == 1024
    body = _multipart_msg(b'{"eventType":"cidEvent","eventState":"inactive"}')
    response = _FakeResponse(chunks=[body * 64] * 17)
    factory = _FakeSessionFactory(_FakeRequestCM(response))
    counts = _fresh_counts()
    with patch.object(aiohttp, "ClientSession", side_effect=factory):
        status = asyncio.run(observe_stream(_StrictClient(), counts, extended=True))
    assert status == "part_limit" and counts["cid_inactive"] == 1024
    assert len(factory.get_calls) == 1 and response.closed


def test_observe_stream_on_open_and_on_live_wiring_order_and_digests(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # on_live and on_open must be keyword-only.
    with pytest.raises(TypeError):
        observe_stream(_StrictClient(), _fresh_counts(), False)  # type: ignore[misc]

    hb = json.dumps({"eventType": "videoloss", "eventState": "inactive"}).encode()
    tamper = json.dumps(
        {
            "ipAddress": "canaryhostlive8k.invalid",
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103, "zone": "canaryzonelive8k"},
        }
    ).encode()
    arm = (
        b"<EventNotificationAlert>"
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<cidEvent><type>armAndDisarm</type></cidEvent>"
        b"</EventNotificationAlert>"
    )
    inactive = json.dumps(
        {
            "eventType": "cidEvent",
            "eventState": "inactive",
            "CIDEvent": {"type": "zoneAlarmTamper"},
        }
    ).encode()

    events: list[str] = []
    live: list[tuple[str, bytes, CIDDetails]] = []
    messages: list[str] = []

    def first_chunk() -> bytes:
        events.append("first_read")
        return _multipart_msg(hb) + _multipart_msg(tamper) + _multipart_msg(tamper)

    def second_chunk() -> bytes:
        return (
            _multipart_msg(inactive)
            + _multipart_msg(arm, ctype="application/xml")
            + b"--MIME_boundary--\r\n"
        )

    resp = _FakeResponse(chunks=[first_chunk, second_chunk])
    factory = _FakeSessionFactory(_FakeRequestCM(resp))
    counts = _fresh_counts()

    async def _run() -> str:
        # Clear event-loop startup debug log ("Using selector: ...") before observing.
        caplog.clear()
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            return await observe_stream(
                _StrictClient(),
                counts,
                extended=True,
                on_message=lambda key, _flags: messages.append(key),
                on_live=lambda key, digest, details: (
                    events.append(f"live:{key}"),
                    live.append((key, digest, details)),
                ),
                on_open=lambda: events.append("open"),
            )

    with caplog.at_level(logging.DEBUG):
        outcome = asyncio.run(_run())

    assert outcome == "complete"
    assert len(factory.get_calls) == 1 and resp.closed
    assert events == [
        "open",
        "first_read",
        "live:cid_zone_alarm_tamper",
        "live:cid_zone_alarm_tamper",
        "live:cid_arm_and_disarm",
    ]
    assert messages == [
        "heartbeat_videoloss_inactive",
        "cid_zone_alarm_tamper",
        "cid_zone_alarm_tamper",
        "cid_inactive",
        "cid_arm_and_disarm",
    ]
    assert counts["cid_zone_alarm_tamper"] == 2
    assert counts["cid_arm_and_disarm"] == 1
    assert counts["cid_inactive"] == 1
    assert counts["heartbeat_videoloss_inactive"] == 1
    assert all(type(d) is bytes and len(d) == 16 for _, d, _ in live)
    assert [det for _, _, det in live] == [CIDDetails(), CIDDetails(), CIDDetails()]
    assert live[0][1] == live[1][1]
    assert live[0][1] != live[2][1]
    assert caplog.records == []
    assert "canaryhostlive8k" not in repr(live)
    assert "canaryzonelive8k" not in repr(live)

    # A second connection produces a different per-parser keyed digest for the same body.
    resp2 = _FakeResponse(chunks=[_multipart_msg(tamper) + b"--MIME_boundary--\r\n"])
    factory2 = _FakeSessionFactory(_FakeRequestCM(resp2))
    live2: list[tuple[str, bytes, CIDDetails]] = []
    with patch.object(aiohttp, "ClientSession", side_effect=factory2):
        outcome2 = asyncio.run(
            observe_stream(
                _StrictClient(),
                _fresh_counts(),
                extended=True,
                on_live=lambda key, digest, details: live2.append((key, digest, details)),
            )
        )
    assert outcome2 == "complete"
    assert len(live2) == 1 and live2[0][0] == "cid_zone_alarm_tamper"
    assert live2[0][1] != live[0][1]
    assert live2[0][2] == CIDDetails()


def test_observe_stream_on_live_forwards_decoded_cid_details_json_and_xml(
    caplog: pytest.LogCaptureFixture,
) -> None:
    tamper = json.dumps(
        {
            "userName": "canaryuserdetail8k",
            "eventType": "cidEvent",
            "eventState": "active",
            "CIDEvent": {"type": "zoneAlarmTamper", "code": 1103, "zone": 0, "system": 1},
        }
    ).encode()
    arm = (
        b'<EventNotificationAlert xmlns="http://www.isapi.org/ver20/XMLSchema">'
        b"<eventType>cidEvent</eventType><eventState>active</eventState>"
        b"<CIDEvent><type>armAndDisarm</type><code>3401</code><system>02</system><zone>4</zone></CIDEvent>"
        b"</EventNotificationAlert>"
    )
    resp = _FakeResponse(
        chunks=[
            _multipart_msg(tamper)
            + _multipart_msg(arm, ctype="application/xml")
            + b"--MIME_boundary--\r\n"
        ]
    )
    factory = _FakeSessionFactory(_FakeRequestCM(resp))
    live: list[tuple[str, bytes, CIDDetails]] = []

    async def _run() -> str:
        caplog.clear()
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            return await observe_stream(
                _StrictClient(),
                _fresh_counts(),
                on_live=lambda key, digest, details: live.append((key, digest, details)),
            )

    with caplog.at_level(logging.DEBUG):
        outcome = asyncio.run(_run())

    assert outcome == "complete"
    assert [(k, det) for k, _, det in live] == [
        ("cid_zone_alarm_tamper", CIDDetails(zone_id=0, area_id=1)),
        (
            "cid_arm_and_disarm",
            CIDDetails(zone_id=None, area_id=2, direction="arm", arming_mode="away"),
        ),
    ]
    assert caplog.records == []
    assert "canaryuserdetail8k" not in repr(live)


def test_observe_stream_on_open_skipped_on_rejected_and_called_once_on_valid_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opens = 0
    lives: list[tuple[str, bytes, CIDDetails]] = []

    def mark_open() -> None:
        nonlocal opens
        opens += 1

    def mark_live(key: str, digest: bytes, details: CIDDetails) -> None:
        lives.append((key, digest, details))

    # Pre-request validation failures never invoke on_open.
    assert asyncio.run(observe_stream(None, _fresh_counts(), on_open=mark_open, on_live=mark_live)) == "invalid"
    assert asyncio.run(observe_stream(_StrictClient(cookie=""), _fresh_counts(), on_open=mark_open)) == "auth_required"

    # Connect error, HTTP 401/403/302/500, and unsupported headers never invoke on_open.
    rejected_cms = [
        (_FakeRequestCM(aiohttp.ServerDisconnectedError("drop")), "connection_error"),
        (_FakeRequestCM(_FakeResponse(status=401)), "auth_required"),
        (_FakeRequestCM(_FakeResponse(status=403)), "auth_required"),
        (_FakeRequestCM(_FakeResponse(status=302)), "http_error"),
        (_FakeRequestCM(_FakeResponse(status=500)), "http_error"),
        (_FakeRequestCM(_FakeResponse(status=200, headers=CIMultiDict({"Content-Type": "application/json"}))), "unsupported"),
        (
            _FakeRequestCM(
                _FakeResponse(
                    status=200,
                    headers=CIMultiDict(
                        {"Content-Type": "multipart/mixed; boundary=b", "Content-Encoding": "gzip"}
                    ),
                )
            ),
            "unsupported",
        ),
    ]
    for cm, expected in rejected_cms:
        factory = _FakeSessionFactory(cm)
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            assert asyncio.run(observe_stream(_StrictClient(), _fresh_counts(), on_open=mark_open, on_live=mark_live)) == expected

    # Connect timeout never invokes on_open.
    monkeypatch.setattr(stream_probe, "CONNECT_TIMEOUT_SECONDS", 0.02)
    factory_to = _FakeSessionFactory(_FakeRequestCM(_FakeResponse(), delay=0.2))
    with patch.object(aiohttp, "ClientSession", side_effect=factory_to):
        assert asyncio.run(observe_stream(_StrictClient(), _fresh_counts(), on_open=mark_open)) == "timeout"

    assert opens == 0
    assert lives == []

    # Valid HTTP 200 multipart invokes on_open exactly once even if first body read hits EOF or error.
    for chunks, expected in (
        ([], "invalid"),
        ([aiohttp.ServerDisconnectedError("mid-stream")], "connection_error"),
    ):
        opens = 0
        resp = _FakeResponse(status=200, chunks=chunks)
        factory = _FakeSessionFactory(_FakeRequestCM(resp))
        with patch.object(aiohttp, "ClientSession", side_effect=factory):
            assert asyncio.run(observe_stream(_StrictClient(), _fresh_counts(), on_open=mark_open, on_live=mark_live)) == expected
        assert opens == 1
        assert lives == []
        assert resp.closed
