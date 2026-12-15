"""Config-flow connection errors with the real form steps and a synthetic client.

No panel, network, or saved credentials. The client stands in for hikaxpro 2.3.1.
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
        self.calls += 1
        outcome = self.outcome
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _handler(kind, saved):
    handler = flow.AxProConfigFlow() if kind == "user" else flow.AxProOptionsFlowHandler()
    handler.hass = MagicMock()

    async def run_executor(func, *args):
        return func(*args)

    handler.hass.async_add_executor_job = run_executor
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

    def factory(host, username, password):
        assert (host, username, password) == (HOST, USER, PASSWORD)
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
    ],
    ids=[
        "requests.ConnectionError",
        "ConnectTimeout",
        "ReadTimeout",
        "SSLError",
        "TimeoutError",
        "ConnectionError",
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
        flow.hikaxpro.errors.IncorrectResponseContentError(),
        flow.hikaxpro.errors.UnexpectedResponseCodeError(401, BODY),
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
@pytest.mark.parametrize("first", [RequestsConnectionError(DETAIL), False])
def test_retry_after_failure_saves_once(kind, first):
    saved = _input()
    handler, entry = _handler(kind, saved)
    created, factory = _clients([first, True])
    with patch.object(flow.hikaxpro, "HikAxPro", factory):
        failed = _submit(handler, kind, saved)
        _assert_unchanged(handler, entry, saved)
        recovered = _submit(handler, kind, saved)
    assert failed["type"] == "form"
    assert failed["errors"]["base"] in {"cannot_connect", "invalid_auth"}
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
