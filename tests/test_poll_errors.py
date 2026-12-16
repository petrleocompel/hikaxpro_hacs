"""Synthetic tests for fixed-label poll error classification and privacy."""

from __future__ import annotations

import asyncio
import gc
import http.client
import importlib.util
import json
import logging
from pathlib import Path
import socket
import ssl
import sys
import types
from types import SimpleNamespace
from unittest.mock import patch
import weakref
from xml.etree import ElementTree as ET
from xml.parsers.expat import ExpatError

import hikaxpro
import pytest
import requests
from requests import exceptions as req_exc
import xmltodict

from custom_components.hikvision_axpro.poll_errors import (
    ERROR_HTTP,
    ERROR_KINDS,
    ERROR_OTHER,
    ERROR_RESPONSE,
    ERROR_TIMEOUT,
    ERROR_TRANSPORT,
    classify_error,
)
from .ha_platforms import _ha_stubs

POLL_ERRORS_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "hikvision_axpro"
    / "poll_errors.py"
)

CANARY_HOST = "canary-panel.invalid"
CANARY_USER = "canary-user"
CANARY_PASS = "canary-password"
CANARY_COOKIE = "WebSession=canary-cookie-token"
CANARY_URL = f"http://{CANARY_HOST}/ISAPI/SecurityCP/status/zones?user={CANARY_USER}"
CANARY_BODY = f'{{"secret":"{CANARY_PASS}","cookie":"{CANARY_COOKIE}"}}'
CANARIES = (
    CANARY_HOST,
    CANARY_USER,
    CANARY_PASS,
    CANARY_COOKIE,
    CANARY_URL,
    CANARY_BODY,
)


def _load_isolated_poll_errors(module_name: str) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, POLL_ERRORS_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_error_kinds_contract() -> None:
    assert ERROR_KINDS == ("timeout", "transport", "http", "response", "other")
    assert isinstance(ERROR_KINDS, tuple)
    assert len(set(ERROR_KINDS)) == 5


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (TimeoutError(CANARY_URL), ERROR_TIMEOUT),
        (asyncio.TimeoutError(CANARY_URL), ERROR_TIMEOUT),
        (socket.timeout(CANARY_URL), ERROR_TIMEOUT),
        (ConnectionError(CANARY_URL), ERROR_TRANSPORT),
        (ConnectionResetError(CANARY_URL), ERROR_TRANSPORT),
        (ConnectionRefusedError(CANARY_URL), ERROR_TRANSPORT),
        (ConnectionAbortedError(CANARY_URL), ERROR_TRANSPORT),
        (BrokenPipeError(CANARY_URL), ERROR_TRANSPORT),
        (http.client.RemoteDisconnected(CANARY_URL), ERROR_TRANSPORT),
        (socket.gaierror(-2, CANARY_HOST), ERROR_TRANSPORT),
        (socket.herror(1, CANARY_HOST), ERROR_TRANSPORT),
        (ssl.SSLError(CANARY_HOST), ERROR_TRANSPORT),
        (ssl.SSLEOFError(CANARY_HOST), ERROR_TRANSPORT),
        (ssl.SSLCertVerificationError(CANARY_HOST), ERROR_TRANSPORT),
        (AssertionError(CANARY_BODY), ERROR_RESPONSE),
        (KeyError(CANARY_PASS), ERROR_RESPONSE),
        (TypeError(CANARY_BODY), ERROR_RESPONSE),
        (ValueError(CANARY_BODY), ERROR_RESPONSE),
        (json.JSONDecodeError(CANARY_BODY, CANARY_BODY, 0), ERROR_RESPONSE),
        (UnicodeDecodeError("utf-8", b"\xff", 0, 1, CANARY_BODY), ERROR_RESPONSE),
        (ExpatError(CANARY_BODY), ERROR_RESPONSE),
        (ET.ParseError(CANARY_BODY), ERROR_RESPONSE),
        (OSError(CANARY_HOST), ERROR_OTHER),
        (FileNotFoundError(CANARY_HOST), ERROR_OTHER),
        (PermissionError(CANARY_HOST), ERROR_OTHER),
        (RuntimeError(CANARY_PASS), ERROR_OTHER),
        (AttributeError(CANARY_PASS), ERROR_OTHER),
        (IndexError(CANARY_PASS), ERROR_OTHER),
        (LookupError(CANARY_PASS), ERROR_OTHER),
        (SyntaxError(CANARY_PASS), ERROR_OTHER),
        (Exception(CANARY_PASS), ERROR_OTHER),
    ],
    ids=lambda item: type(item).__name__ if isinstance(item, BaseException) else str(item),
)
def test_builtin_and_stdlib_exceptions(exc: Exception, expected: str) -> None:
    label = classify_error(exc)
    assert label == expected
    assert label in ERROR_KINDS


def test_real_parser_failures_classify_as_response() -> None:
    for call in (
        lambda: json.loads("{invalid"),
        lambda: ET.fromstring("<unclosed"),
        lambda: xmltodict.parse("<unclosed"),
        lambda: b"\xff".decode("utf-8"),
    ):
        with pytest.raises(Exception) as caught:
            call()
        assert classify_error(caught.value) == ERROR_RESPONSE

    response = requests.Response()
    response._content = b"not-json-body"
    with pytest.raises(req_exc.JSONDecodeError) as caught_json:
        response.json()
    assert classify_error(caught_json.value) == ERROR_RESPONSE


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (req_exc.Timeout(CANARY_URL), ERROR_TIMEOUT),
        (req_exc.ConnectTimeout(CANARY_URL), ERROR_TIMEOUT),
        (req_exc.ReadTimeout(CANARY_URL), ERROR_TIMEOUT),
        (req_exc.ConnectionError(CANARY_URL), ERROR_TRANSPORT),
        (req_exc.ProxyError(CANARY_URL), ERROR_TRANSPORT),
        (req_exc.SSLError(CANARY_URL), ERROR_TRANSPORT),
        (req_exc.ChunkedEncodingError(CANARY_URL), ERROR_TRANSPORT),
        (req_exc.RetryError(CANARY_URL), ERROR_TRANSPORT),
        (req_exc.HTTPError(CANARY_BODY), ERROR_HTTP),
        (req_exc.TooManyRedirects(CANARY_URL), ERROR_HTTP),
        (req_exc.JSONDecodeError(CANARY_BODY, CANARY_BODY, 0), ERROR_RESPONSE),
        (req_exc.InvalidJSONError(CANARY_BODY), ERROR_RESPONSE),
        (req_exc.ContentDecodingError(CANARY_BODY), ERROR_RESPONSE),
        (req_exc.CompatJSONDecodeError(CANARY_BODY, CANARY_BODY, 0), ERROR_RESPONSE),
        (req_exc.RequestException(CANARY_URL), ERROR_OTHER),
        (req_exc.InvalidURL(CANARY_URL), ERROR_OTHER),
        (req_exc.InvalidProxyURL(CANARY_URL), ERROR_OTHER),
        (req_exc.InvalidSchema(CANARY_URL), ERROR_OTHER),
        (req_exc.MissingSchema(CANARY_URL), ERROR_OTHER),
        (req_exc.InvalidHeader(CANARY_COOKIE), ERROR_OTHER),
        (req_exc.URLRequired(CANARY_URL), ERROR_OTHER),
        (req_exc.StreamConsumedError(CANARY_BODY), ERROR_OTHER),
        (req_exc.UnrewindableBodyError(CANARY_BODY), ERROR_OTHER),
        (req_exc.BaseHTTPError(CANARY_BODY), ERROR_OTHER),
        (req_exc.RequestsWarning(CANARY_BODY), ERROR_OTHER),
    ],
    ids=lambda item: type(item).__name__ if isinstance(item, BaseException) else str(item),
)
def test_requests_exceptions(exc: Exception, expected: str) -> None:
    label = classify_error(exc)
    assert label == expected
    assert label in ERROR_KINDS


def test_hikaxpro_client_exceptions() -> None:
    http_err = hikaxpro.errors.UnexpectedResponseCodeError(503, CANARY_BODY)
    content_err = hikaxpro.errors.IncorrectResponseContentError()
    assert classify_error(http_err) == ERROR_HTTP
    assert classify_error(content_err) == ERROR_RESPONSE

    client = hikaxpro.HikAxPro(CANARY_HOST, CANARY_USER, CANARY_PASS)
    bad_status = SimpleNamespace(status_code=500, text=CANARY_BODY, content=CANARY_BODY.encode())
    with patch.object(requests.Session, "send", return_value=bad_status):
        with pytest.raises(hikaxpro.errors.UnexpectedResponseCodeError) as caught_http:
            client.host_status()
    assert classify_error(caught_http.value) == ERROR_HTTP

    bad_xml = SimpleNamespace(
        status_code=200,
        content=b"<broken",
        text="<broken",
        headers={},
    )
    with patch.object(requests.Session, "send", return_value=bad_xml):
        with pytest.raises(hikaxpro.errors.IncorrectResponseContentError) as caught_xml:
            client.get_session_params()
    assert classify_error(caught_xml.value) == ERROR_RESPONSE


def test_ambiguous_exception_hierarchies() -> None:
    # Real multiple-inheritance hierarchies in requests and stdlib.
    assert issubclass(req_exc.ConnectTimeout, req_exc.ConnectionError)
    assert issubclass(req_exc.ConnectTimeout, req_exc.Timeout)
    assert classify_error(req_exc.ConnectTimeout()) == ERROR_TIMEOUT

    assert issubclass(req_exc.JSONDecodeError, req_exc.RequestException)
    assert issubclass(req_exc.JSONDecodeError, OSError)
    assert issubclass(req_exc.JSONDecodeError, ValueError)
    assert classify_error(req_exc.JSONDecodeError("bad", "doc", 0)) == ERROR_RESPONSE

    assert issubclass(req_exc.ContentDecodingError, req_exc.RequestException)
    assert issubclass(req_exc.ContentDecodingError, req_exc.BaseHTTPError)
    assert classify_error(req_exc.ContentDecodingError()) == ERROR_RESPONSE

    for req_value_err in (
        req_exc.InvalidURL(CANARY_URL),
        req_exc.InvalidProxyURL(CANARY_URL),
        req_exc.InvalidSchema(CANARY_URL),
        req_exc.MissingSchema(CANARY_URL),
        req_exc.InvalidHeader(CANARY_COOKIE),
    ):
        assert isinstance(req_value_err, ValueError)
        assert isinstance(req_value_err, req_exc.RequestException)
        assert classify_error(req_value_err) == ERROR_OTHER

    stream_err = req_exc.StreamConsumedError()
    assert isinstance(stream_err, TypeError)
    assert isinstance(stream_err, req_exc.RequestException)
    assert classify_error(stream_err) == ERROR_OTHER

    cert_err = ssl.SSLCertVerificationError(CANARY_HOST)
    assert isinstance(cert_err, ValueError)
    assert isinstance(cert_err, ssl.SSLError)
    assert classify_error(cert_err) == ERROR_TRANSPORT

    # Synthetic conflicting multiple-inheritance regressions.
    class _TimeoutAndConnection(req_exc.ConnectionError, req_exc.Timeout):
        pass

    class _TimeoutAndHttp(TimeoutError, hikaxpro.errors.UnexpectedResponseCodeError):
        def __init__(self) -> None:
            TimeoutError.__init__(self, "timeout")

    class _HttpAndValueError(hikaxpro.errors.UnexpectedResponseCodeError, ValueError):
        pass

    class _HttpAndConnection(req_exc.HTTPError, req_exc.ConnectionError):
        pass

    class _JsonAndConnection(req_exc.JSONDecodeError, req_exc.ConnectionError):
        pass

    class _ContentAndRuntime(hikaxpro.errors.IncorrectResponseContentError, RuntimeError):
        pass

    class _RequestAndKeyError(req_exc.RequestException, KeyError):
        pass

    assert classify_error(_TimeoutAndConnection()) == ERROR_TIMEOUT
    assert classify_error(_TimeoutAndHttp()) == ERROR_TIMEOUT
    assert classify_error(_HttpAndValueError(502, CANARY_BODY)) == ERROR_HTTP
    assert classify_error(_HttpAndConnection()) == ERROR_HTTP
    assert classify_error(_JsonAndConnection("bad", "doc", 0)) == ERROR_RESPONSE
    assert classify_error(_ContentAndRuntime()) == ERROR_RESPONSE
    assert classify_error(_RequestAndKeyError()) == ERROR_OTHER


def test_no_eager_imports_when_external_packages_absent() -> None:
    stripped = {
        name: mod
        for name, mod in sys.modules.items()
        if not name.startswith(
            ("requests", "hikaxpro", "errors", "homeassistant", "xmltodict")
        )
    }
    with patch.dict(sys.modules, stripped, clear=True):
        isolated = _load_isolated_poll_errors("_poll_errors_isolated_no_deps")
        assert "requests" not in sys.modules
        assert "requests.exceptions" not in sys.modules
        assert "hikaxpro" not in sys.modules
        assert "homeassistant" not in sys.modules
        assert isolated.classify_error(TimeoutError()) == ERROR_TIMEOUT
        assert isolated.classify_error(ConnectionResetError()) == ERROR_TRANSPORT
        assert isolated.classify_error(ValueError()) == ERROR_RESPONSE
        assert isolated.classify_error(ExpatError()) == ERROR_RESPONSE
        assert isolated.classify_error(OSError()) == ERROR_OTHER


def test_ha_test_stubs_and_malformed_stubs_compatibility() -> None:
    stubs = _ha_stubs()
    stub_req_exc = stubs["requests.exceptions"]
    stub_hik_errors = stubs["hikaxpro"].errors

    class _StubConnectTimeout(stub_req_exc.ConnectionError, stub_req_exc.Timeout):
        pass

    with patch.dict(sys.modules, stubs):
        isolated = _load_isolated_poll_errors("_poll_errors_isolated_ha_stubs")
        assert isolated.classify_error(stub_req_exc.Timeout()) == ERROR_TIMEOUT
        assert isolated.classify_error(_StubConnectTimeout()) == ERROR_TIMEOUT
        assert isolated.classify_error(stub_req_exc.ConnectionError()) == ERROR_TRANSPORT
        assert (
            isolated.classify_error(
                stub_hik_errors.UnexpectedResponseCodeError(503, CANARY_BODY)
            )
            == ERROR_HTTP
        )
        assert (
            isolated.classify_error(stub_hik_errors.IncorrectResponseContentError())
            == ERROR_RESPONSE
        )

    # Stub exceptions raised after patch.dict exits still match, as do real ones.
    assert isolated.classify_error(stub_req_exc.Timeout()) == ERROR_TIMEOUT
    assert isolated.classify_error(stub_req_exc.ConnectionError()) == ERROR_TRANSPORT
    assert (
        isolated.classify_error(
            stub_hik_errors.UnexpectedResponseCodeError(401, CANARY_BODY)
        )
        == ERROR_HTTP
    )
    assert (
        isolated.classify_error(stub_hik_errors.IncorrectResponseContentError())
        == ERROR_RESPONSE
    )
    assert isolated.classify_error(req_exc.ReadTimeout()) == ERROR_TIMEOUT
    assert (
        isolated.classify_error(
            hikaxpro.errors.UnexpectedResponseCodeError(500, CANARY_BODY)
        )
        == ERROR_HTTP
    )

    bad_req_stub = types.ModuleType("requests.exceptions")
    bad_req_stub.Timeout = "not-a-type"  # type: ignore[attr-defined]
    bad_req_stub.HTTPError = 123  # type: ignore[attr-defined]
    bad_hik_stub = types.ModuleType("hikaxpro")
    bad_hik_stub.errors = SimpleNamespace(  # type: ignore[attr-defined]
        UnexpectedResponseCodeError=object,
        IncorrectResponseContentError=None,
    )
    with patch.dict(
        sys.modules,
        {"requests.exceptions": bad_req_stub, "hikaxpro": bad_hik_stub},
    ):
        assert classify_error(RuntimeError("x")) == ERROR_OTHER
        assert classify_error(TimeoutError()) == ERROR_TIMEOUT


def test_privacy_never_inspects_strings_fields_logs_or_retains(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Misleading text or attached response/request data never influences labels.
    misleading = [
        (RuntimeError(f"TimeoutError 503 ConnectionError JSONDecodeError {CANARY_PASS}"), ERROR_OTHER),
        (ValueError(f"timed out 401 connection refused {CANARY_URL}"), ERROR_RESPONSE),
        (TimeoutError(f"invalid json 500 {CANARY_BODY}"), ERROR_TIMEOUT),
        (ConnectionError(f"HTTP 401 invalid json {CANARY_COOKIE}"), ERROR_TRANSPORT),
    ]
    with caplog.at_level(logging.NOTSET):
        for exc, expected in misleading:
            label = classify_error(exc)
            assert label == expected
            for canary in CANARIES:
                assert canary not in label

    # Poisonous subclasses prove __str__, __repr__, __format__, __getattr__, and
    # dynamic properties are never read during classification.
    def _make_poison(base: type[Exception]) -> Exception:
        class _Poison(base):  # type: ignore[valid-type, misc]
            @property
            def response(self):
                raise AssertionError("must not inspect response")

            @property
            def request(self):
                raise AssertionError("must not inspect request")

            @property
            def args(self):
                raise AssertionError("must not inspect args")

            def __str__(self) -> str:
                raise AssertionError("must not stringify")

            def __repr__(self) -> str:
                raise AssertionError("must not repr")

            def __format__(self, spec: str) -> str:
                raise AssertionError("must not format")

            def __getattr__(self, name: str):
                raise AssertionError(f"must not access {name}")

        return base.__new__(_Poison)

    poison_cases = [
        (TimeoutError, ERROR_TIMEOUT),
        (ConnectionResetError, ERROR_TRANSPORT),
        (req_exc.ConnectTimeout, ERROR_TIMEOUT),
        (req_exc.HTTPError, ERROR_HTTP),
        (req_exc.JSONDecodeError, ERROR_RESPONSE),
        (req_exc.InvalidURL, ERROR_OTHER),
        (hikaxpro.errors.UnexpectedResponseCodeError, ERROR_HTTP),
        (hikaxpro.errors.IncorrectResponseContentError, ERROR_RESPONSE),
        (ValueError, ERROR_RESPONSE),
        (RuntimeError, ERROR_OTHER),
    ]
    with caplog.at_level(logging.NOTSET):
        for base, expected in poison_cases:
            assert classify_error(_make_poison(base)) == expected

    assert caplog.records == []

    # Classification does not retain references to exceptions or payloads.
    class _TrackedPayload:
        pass

    class _TrackedError(ValueError):
        pass

    payload = _TrackedPayload()
    err = _TrackedError(CANARY_BODY)
    err.payload = payload  # type: ignore[attr-defined]
    err_ref = weakref.ref(err)
    payload_ref = weakref.ref(payload)
    assert classify_error(err) == ERROR_RESPONSE
    del err, payload
    gc.collect()
    assert err_ref() is None
    assert payload_ref() is None
