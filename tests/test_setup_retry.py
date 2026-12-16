"""Setup error handling with the real HA exception classes and no I/O."""

import asyncio
import traceback
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from xml.parsers.expat import ExpatError

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError, ReadTimeout

from custom_components import hikvision_axpro as component


@pytest.fixture
def setup_env():
    other = {component.DATA_COORDINATOR: object()}
    hass = SimpleNamespace(
        data={component.DOMAIN: {"other": other}},
        async_add_executor_job=AsyncMock(),
        config_entries=SimpleNamespace(async_forward_entry_setups=AsyncMock()),
    )
    entry = SimpleNamespace(entry_id="failing", data={key: "synthetic" for key in (
        component.CONF_HOST, component.CONF_USERNAME, component.CONF_PASSWORD,
        component.CONF_ENABLED, component.ATTR_CODE_FORMAT, component.CONF_CODE,
        component.USE_CODE_ARMING,
    )})
    with (
        patch.object(component, "migrate_unique_ids", return_value=True),
        patch.object(component, "migrate_invalid_entity_ids"),
        patch.object(component.hikaxpro, "HikAxPro"),
        patch.object(component, "HikAxProDataUpdateCoordinator") as coordinator,
    ):
        yield hass, entry, coordinator
    assert hass.data[component.DOMAIN] == {"other": other}


@pytest.mark.parametrize("failure_step", [0, 1, 2])
@pytest.mark.parametrize("error_type", [RequestsConnectionError, ReadTimeout, TimeoutError])
def test_requests_connection_error_causes_setup_retry(setup_env, failure_step, error_type):
    hass, entry, _ = setup_env
    failure = error_type("network unreachable at private-host?username=private-user")
    results = [True, "mac", "initialized"]
    results[failure_step] = failure
    hass.async_add_executor_job.side_effect = results
    with pytest.raises(component.ConfigEntryNotReady) as caught:
        asyncio.run(component.async_setup_entry(hass, entry))
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    assert "private-" not in "".join(traceback.format_exception(caught.value))
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()


@pytest.mark.parametrize("failure_step", [0, 1, 2])
@pytest.mark.parametrize("error", [
    AssertionError("private"), ExpatError("private"), KeyError("private"),
    ValueError("private"), TypeError("private"),
    component.hikaxpro.errors.UnexpectedResponseCodeError(503, "private"),
    component.hikaxpro.errors.IncorrectResponseContentError(),
])
def test_bad_setup_response_is_retryable_and_sanitized(setup_env, failure_step, error):
    hass, entry, _ = setup_env
    results = [True, "mac", None]
    results[failure_step] = error
    hass.async_add_executor_job.side_effect = results
    with pytest.raises(component.ConfigEntryNotReady, match="Invalid AX Pro setup response") as caught:
        asyncio.run(component.async_setup_entry(hass, entry))
    assert "private" not in str(caught.value)
    assert caught.value.__suppress_context__
    assert hass.async_add_executor_job.await_count == failure_step + 1
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()


@pytest.mark.parametrize("mac", [None, "", "   "])
def test_missing_panel_identity_retries_before_device_registration(setup_env, mac):
    hass, entry, coordinator = setup_env
    hass.async_add_executor_job.side_effect = [True, mac]
    with pytest.raises(component.ConfigEntryNotReady, match="identity"):
        asyncio.run(component.async_setup_entry(hass, entry))
    coordinator.assert_not_called()
    assert hass.async_add_executor_job.await_count == 2


@pytest.mark.parametrize("failure", [RuntimeError("platform error"), asyncio.CancelledError()])
def test_failed_forwarding_keeps_only_the_other_coordinator(setup_env, failure):
    hass, entry, _ = setup_env
    hass.async_add_executor_job.side_effect = [True, "00:11:22:33:44:55", None]
    hass.config_entries.async_forward_entry_setups.side_effect = failure
    with pytest.raises(type(failure)):
        asyncio.run(component.async_setup_entry(hass, entry))
    hass.config_entries.async_forward_entry_setups.assert_awaited_once()


@pytest.mark.parametrize("failure_step", (0, 1, 2))
@pytest.mark.parametrize(("failure", "expected", "reason"), [
    (component.hikaxpro.errors.LockedOut(retry_after=80), component.ConfigEntryAuthFailed, "locked"),
    (component.hikaxpro.errors.BadCredentials(retries_left=0), component.ConfigEntryAuthFailed, "credentials"),
    (component.hikaxpro.errors.Forbidden(), component.ConfigEntryError, "permission"),
    (component.hikaxpro.errors.Unsupported(), component.ConfigEntryError, "unsupported"),
    (component.hikaxpro.errors.SessionExpired(), component.ConfigEntryNotReady, "response"),
    (component.hikaxpro.errors.RequestTimeout(), component.ConfigEntryNotReady, "connection"),
    (component.hikaxpro.errors.Unreachable(), component.ConfigEntryNotReady, "connection"),
])
def test_v3_setup_error_at_each_stage(setup_env, failure_step, failure, expected, reason):
    hass, entry, _ = setup_env
    results = [True, "mac", None]
    results[failure_step] = failure
    hass.async_add_executor_job.side_effect = results
    with pytest.raises(expected, match=reason) as caught:
        asyncio.run(component.async_setup_entry(hass, entry))
    assert type(caught.value) is expected
    assert hass.async_add_executor_job.await_count == failure_step + 1
    assert hass.async_add_executor_job.await_args_list[0].args == (
        component.hikaxpro.HikAxPro.return_value.connect_or_raise,
    )
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()
