"""Config-flow login and connection errors with real form steps and hikaxpro 3.0.0b1.

No panel, network, or saved credentials.
"""
import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ConnectTimeout, InvalidURL, ReadTimeout, RetryError, SSLError

from custom_components.hikvision_axpro import config_flow as flow

HOST = "canary-host.invalid"
USER = "canary-user"
PASSWORD = "canary-password"
CODE = "canary-code"
DETAIL = "canary-network-detail"
BODY = "canary-response-body"
CANARIES = (HOST, USER, PASSWORD, CODE, DETAIL, BODY)

SESSION_CAP_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b"<SessionLoginCap>"
    b"<sessionID>canary-session-id</sessionID>"
    b"<challenge>canary-challenge</challenge>"
    b"<iterations>100</iterations>"
    b"<isIrreversible>true</isIrreversible>"
    b"<salt>canary-salt</salt>"
    b"<sessionIDVersion>2</sessionIDVersion>"
    b"</SessionLoginCap>"
)
SESSION_OK_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b"<SessionLogin><statusValue>200</statusValue></SessionLogin>"
)


def _input(**overrides):
    data = {
        flow.CONF_HOST: HOST,
        flow.CONF_USERNAME: USER,
        flow.CONF_PASSWORD: PASSWORD,
        flow.CONF_CODE: CODE,
        flow.ATTR_CODE_FORMAT: "TEXT",
        flow.CONF_ENABLED: True,
    }
    data.update(overrides)
    return flow.CONFIGURE_SCHEMA(data)


class _Client:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = 0

    def connect(self):
        raise AssertionError("Config flow must call connect_or_raise(), not connect()")

    def connect_or_raise(self):
        self.calls += 1
        outcome = self.outcome
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _handler(kind, saved):
    handler = flow.AxProConfigFlow() if kind == "user" else flow.AxProOptionsFlowHandler()
    handler.hass = MagicMock()
    executor_targets = []

    async def run_executor(func, *args):
        executor_targets.append((func, args))
        return func(*args)

    handler.hass.async_add_executor_job = run_executor
    handler.hass._executor_targets = executor_targets
    entry = None
    if kind == "options":
        handler.handler = "entry-1"
        entry = SimpleNamespace(data=dict(saved), entry_id="entry-1")
        handler.hass.config_entries.async_get_known_entry.return_value = entry
    return handler, entry


def _submit(handler, kind, data):
    step = handler.async_step_user if kind == "user" else handler.async_step_init
    return asyncio.run(step(data))


def _clients(outcomes):
    created = []
    remaining = list(outcomes)

    def factory(host, username, password, **kwargs):
        assert (host, username, password) == (HOST, USER, PASSWORD)
        assert kwargs == {"user_level": flow.hikaxpro.USER_LEVEL_ADMIN_OPERATOR}
        client = _Client(remaining.pop(0))
        created.append(client)
        return client

    return created, factory


def _assert_private(caplog):
    parts = [caplog.text]
    for record in caplog.records:
        parts.append(record.getMessage())
        if record.args:
            parts.append(repr(record.args))
        if record.exc_text:
            parts.append(record.exc_text)
        if record.exc_info and record.exc_info[1] is not None:
            parts.append(str(record.exc_info[1]))
            parts.append(repr(record.exc_info[1].__dict__))
    blob = "\n".join(parts)
    for canary in CANARIES:
        assert canary not in blob


def _assert_unchanged(handler, entry, saved):
    handler.hass.config_entries.async_update_entry.assert_not_called()
    handler.hass.config_entries.async_schedule_reload.assert_not_called()
    if entry is not None:
        assert entry.data == saved


def _response(status_code, content=b"", headers=None):
    return SimpleNamespace(
        status_code=status_code,
        content=content,
        headers=headers or {},
    )


@pytest.mark.parametrize("kind", ["user", "options"])
@pytest.mark.parametrize(
    "error_type",
    [
        RequestsConnectionError,
        ConnectTimeout,
        ReadTimeout,
        SSLError,
        TimeoutError,
        ConnectionError,
        flow.hikaxpro.errors.RequestTimeout,
        flow.hikaxpro.errors.Unreachable,
    ],
    ids=[
        "requests.ConnectionError",
        "ConnectTimeout",
        "ReadTimeout",
        "SSLError",
        "TimeoutError",
        "ConnectionError",
        "RequestTimeout",
        "Unreachable",
    ],
)
def test_connection_failure_keeps_the_form_and_saved_entry(kind, error_type, caplog):
    saved = _input()
    handler, entry = _handler(kind, saved)
    created, factory = _clients([error_type(f"{DETAIL} {USER} {PASSWORD}")])
    with (
        patch.object(flow.hikaxpro, "HikAxPro", factory),
        caplog.at_level(logging.DEBUG),
    ):
        result = _submit(handler, kind, saved)
    assert result["type"] == "form"
    assert result["errors"] == {"base": "cannot_connect"}
    assert result["description_placeholders"] is None
    assert created[0].calls == 1
    assert handler.hass._executor_targets == [(created[0].connect_or_raise, ())]
    assert "Unable to validate" not in caplog.text
    _assert_private(caplog)
    _assert_unchanged(handler, entry, saved)


@pytest.mark.parametrize("kind", ["user", "options"])
@pytest.mark.parametrize(
    ("error", "expected_error_key"),
    [
        (flow.hikaxpro.errors.LockedOut(401, retry_after=180), "account_locked"),
        (flow.hikaxpro.errors.BadCredentials(401, retries_left=2), "invalid_auth"),
        (flow.hikaxpro.errors.SessionExpired(401), "cannot_connect"),
        (flow.hikaxpro.errors.Forbidden(403), "forbidden"),
        (flow.hikaxpro.errors.Unsupported(404), "unsupported"),
        (flow.hikaxpro.errors.IncorrectResponseContentError(), "invalid_response"),
        (flow.hikaxpro.errors.DeviceRejected(500), "device_rejected"),
        (flow.hikaxpro.errors.RequestTimeout(), "cannot_connect"),
        (flow.hikaxpro.errors.Unreachable(), "cannot_connect"),
    ],
    ids=lambda item: item if isinstance(item, str) else type(item).__name__,
)
def test_typed_beta_errors_map_consistently_across_config_and_options(
    kind, error, expected_error_key, caplog
):
    saved = _input()
    handler, entry = _handler(kind, saved)
    created, factory = _clients([error])
    with (
        patch.object(flow.hikaxpro, "HikAxPro", factory),
        caplog.at_level(logging.DEBUG),
    ):
        result = _submit(handler, kind, saved)
    assert result["type"] == "form"
    assert result["errors"] == {"base": expected_error_key}
    assert result["description_placeholders"] is None
    assert created[0].calls == 1
    assert handler.hass._executor_targets == [(created[0].connect_or_raise, ())]
    if kind == "options":
        assert result["data_schema"]({}) == saved
    assert "Unable to validate" not in caplog.text
    _assert_private(caplog)
    _assert_unchanged(handler, entry, saved)


@pytest.mark.parametrize("kind", ["user", "options"])
def test_false_connect_is_invalid_auth_without_another_call(kind, caplog):
    saved = _input()
    handler, entry = _handler(kind, saved)
    created, factory = _clients([False])
    with (
        patch.object(flow.hikaxpro, "HikAxPro", factory),
        caplog.at_level(logging.DEBUG),
    ):
        result = _submit(handler, kind, saved)
    assert result["errors"] == {"base": "invalid_auth"}
    assert created[0].calls == 1
    assert "Unable to validate" not in caplog.text
    _assert_private(caplog)
    _assert_unchanged(handler, entry, saved)


@pytest.mark.parametrize("kind", ["user", "options"])
@pytest.mark.parametrize(
    "error",
    [
        RetryError(DETAIL),
        InvalidURL(USER),
        requests.exceptions.RequestException(f"401 Unauthorized {PASSWORD}"),
        flow.hikaxpro.errors.UnexpectedResponseCodeError(401, BODY),
        flow.hikaxpro.errors.AuthenticationError(401),
        flow.hikaxpro.errors.LogSearchError(DETAIL),
        flow.hikaxpro.errors.HikAxProError(f"{DETAIL} {PASSWORD}"),
        ValueError(PASSWORD),
        OSError(DETAIL),
    ],
    ids=lambda error: type(error).__name__,
)
def test_other_failures_stay_unknown_and_are_not_treated_as_bad_credentials(kind, error, caplog):
    saved = _input()
    handler, entry = _handler(kind, saved)
    created, factory = _clients([error])
    with (
        patch.object(flow.hikaxpro, "HikAxPro", factory),
        caplog.at_level(logging.DEBUG),
    ):
        result = _submit(handler, kind, saved)
    assert result["type"] == "form"
    assert result["errors"] == {"base": "unknown"}
    assert created[0].calls == 1
    assert caplog.text.count("Unable to validate AX Pro configuration") == 1
    _assert_private(caplog)
    _assert_unchanged(handler, entry, saved)


@pytest.mark.parametrize("kind", ["user", "options"])
@pytest.mark.parametrize(
    ("first", "expected_error_key"),
    [
        (RequestsConnectionError(DETAIL), "cannot_connect"),
        (flow.hikaxpro.errors.RequestTimeout(), "cannot_connect"),
        (flow.hikaxpro.errors.SessionExpired(401), "cannot_connect"),
        (flow.hikaxpro.errors.LockedOut(401, retry_after=60), "account_locked"),
        (flow.hikaxpro.errors.BadCredentials(401, retries_left=1), "invalid_auth"),
        (False, "invalid_auth"),
    ],
)
def test_retry_after_failure_saves_once(kind, first, expected_error_key):
    saved = _input()
    handler, entry = _handler(kind, saved)
    created, factory = _clients([first, True])
    with patch.object(flow.hikaxpro, "HikAxPro", factory):
        failed = _submit(handler, kind, saved)
        _assert_unchanged(handler, entry, saved)
        recovered = _submit(handler, kind, saved)
    assert failed["type"] == "form"
    assert failed["errors"] == {"base": expected_error_key}
    assert [client.calls for client in created] == [1, 1]
    if kind == "user":
        assert recovered["type"] == "create_entry"
        assert recovered["data"] == saved
        assert recovered["title"] == f"Hikvision_axpro_{HOST}"
        _assert_unchanged(handler, entry, saved)
    else:
        assert recovered["type"] == "create_entry"
        assert recovered["data"] == {}
        handler.hass.config_entries.async_update_entry.assert_called_once_with(entry, data=saved)
        handler.hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)
        assert entry.data == saved


def test_connection_error_is_raised_without_its_context():
    saved = _input()
    handler, _entry = _handler("user", saved)
    secret = RequestsConnectionError(f"http://{HOST}/capabilities?username={USER} {PASSWORD}")
    _created, factory = _clients([secret])
    with patch.object(flow.hikaxpro, "HikAxPro", factory):
        with pytest.raises(flow.CannotConnect) as caught:
            asyncio.run(flow.validate_input(handler.hass, saved))
    error = caught.value
    assert error.__cause__ is None
    assert error.__context__ is None
    assert PASSWORD not in str(error)
    assert USER not in repr(error)
    assert secret.__traceback__ is not None


@pytest.mark.parametrize(
    ("source_error", "expected_flow_error"),
    [
        (flow.hikaxpro.errors.LockedOut(401, BODY, retry_after=90), flow.AccountLocked),
        (flow.hikaxpro.errors.BadCredentials(401, BODY, retries_left=1), flow.InvalidAuth),
        (flow.hikaxpro.errors.SessionExpired(401, BODY), flow.CannotConnect),
        (flow.hikaxpro.errors.Forbidden(403, BODY), flow.Forbidden),
        (flow.hikaxpro.errors.Unsupported(404, BODY), flow.Unsupported),
        (flow.hikaxpro.errors.IncorrectResponseContentError(f"{DETAIL} {PASSWORD}"), flow.InvalidResponse),
        (flow.hikaxpro.errors.DeviceRejected(500, BODY), flow.DeviceRejected),
        (flow.hikaxpro.errors.RequestTimeout(f"{DETAIL} {USER}"), flow.CannotConnect),
        (flow.hikaxpro.errors.Unreachable(f"{DETAIL} {PASSWORD}"), flow.CannotConnect),
    ],
    ids=lambda item: item.__name__ if isinstance(item, type) else type(item).__name__,
)
def test_mapped_beta_errors_are_raised_without_context(source_error, expected_flow_error):
    saved = _input()
    handler, _entry = _handler("user", saved)
    _created, factory = _clients([source_error])
    with patch.object(flow.hikaxpro, "HikAxPro", factory):
        with pytest.raises(expected_flow_error) as caught:
            asyncio.run(flow.validate_input(handler.hass, saved))
    error = caught.value
    assert type(error) is expected_flow_error
    assert error.__cause__ is None
    assert error.__context__ is None
    for canary in CANARIES:
        assert canary not in str(error)
        assert canary not in repr(error)
    assert source_error.__traceback__ is not None


@pytest.mark.parametrize("kind", ["user", "options"])
def test_invalid_code_never_constructs_a_client(kind):
    saved = _input(**{
        flow.ATTR_CODE_FORMAT: "NUMBER",
        flow.CONF_CODE: "not-digits",
    })
    handler, entry = _handler(kind, saved)
    with patch.object(flow.hikaxpro, "HikAxPro") as client:
        result = _submit(handler, kind, saved)
    client.assert_not_called()
    assert result["errors"] == {"base": "invalid_code"}
    _assert_unchanged(handler, entry, saved)


@pytest.mark.parametrize("kind", ["user", "options"])
def test_real_beta_client_success_uses_admin_operator_user_level(kind, caplog):
    saved = _input()
    handler, entry = _handler(kind, saved)
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if len(calls) == 1:
            return _response(200, SESSION_CAP_XML)
        return _response(
            200,
            SESSION_OK_XML,
            headers={"Set-Cookie": "WebSession=canary-cookie; Path=/; HttpOnly"},
        )

    with (
        patch.object(flow.hikaxpro.requests, "request", side_effect=fake_request),
        caplog.at_level(logging.DEBUG),
    ):
        result = _submit(handler, kind, saved)

    assert len(calls) == 2
    assert calls[0][0] == "GET"
    assert calls[0][2]["headers"] == {
        "X-Userlevel": str(flow.hikaxpro.USER_LEVEL_ADMIN_OPERATOR)
    }
    assert calls[1][0] == "POST"
    assert result["type"] == "create_entry"
    if kind == "user":
        assert result["data"] == saved
        assert result["title"] == f"Hikvision_axpro_{HOST}"
    else:
        assert result["data"] == {}
        handler.hass.config_entries.async_update_entry.assert_called_once_with(entry, data=saved)
        handler.hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)
    _assert_private(caplog)


@pytest.mark.parametrize("kind", ["user", "options"])
@pytest.mark.parametrize(
    ("responses", "expected_error_key", "expected_http_calls"),
    [
        (
            [
                _response(200, SESSION_CAP_XML),
                _response(
                    401,
                    b"<SessionLogin><lockStatus>lock</lockStatus><unlockTime>120</unlockTime></SessionLogin>",
                ),
            ],
            "account_locked",
            2,
        ),
        (
            [
                _response(200, SESSION_CAP_XML),
                _response(
                    401,
                    b"<ResponseStatus><subStatusCode>badAuthorization</subStatusCode></ResponseStatus>",
                ),
            ],
            "invalid_auth",
            2,
        ),
        (
            [
                _response(
                    200,
                    b"<ResponseStatus><subStatusCode>sessionExpired</subStatusCode></ResponseStatus>",
                ),
            ],
            "cannot_connect",
            1,
        ),
        (
            [_response(403, b"<ResponseStatus><subStatusCode>lowPrivilege</subStatusCode></ResponseStatus>")],
            "forbidden",
            1,
        ),
        (
            [_response(404, b"<ResponseStatus><subStatusCode>notSupport</subStatusCode></ResponseStatus>")],
            "unsupported",
            1,
        ),
        (
            [_response(200, b"not-valid-xml")],
            "invalid_response",
            1,
        ),
        (
            [_response(500, b"<ResponseStatus><statusCode>6</statusCode><statusString>Device Error</statusString></ResponseStatus>")],
            "device_rejected",
            1,
        ),
        (
            [ConnectTimeout(f"{DETAIL} {PASSWORD}")],
            "cannot_connect",
            1,
        ),
        (
            [RequestsConnectionError(f"{DETAIL} {USER}")],
            "cannot_connect",
            1,
        ),
    ],
    ids=[
        "locked_out",
        "bad_credentials",
        "session_expired",
        "forbidden",
        "unsupported",
        "malformed_xml",
        "device_rejected",
        "connect_timeout",
        "connection_error",
    ],
)
def test_real_beta_client_failures_map_without_extra_calls_or_leaks(
    kind, responses, expected_error_key, expected_http_calls, caplog
):
    saved = _input()
    handler, entry = _handler(kind, saved)
    remaining = list(responses)
    http_calls = 0

    def fake_request(_method, _url, **_kwargs):
        nonlocal http_calls
        http_calls += 1
        outcome = remaining.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    with (
        patch.object(flow.hikaxpro.requests, "request", side_effect=fake_request),
        caplog.at_level(logging.DEBUG),
    ):
        result = _submit(handler, kind, saved)

    assert result["type"] == "form"
    assert result["errors"] == {"base": expected_error_key}
    assert result["description_placeholders"] is None
    assert http_calls == expected_http_calls
    assert "Unable to validate" not in caplog.text
    _assert_private(caplog)
    _assert_unchanged(handler, entry, saved)
