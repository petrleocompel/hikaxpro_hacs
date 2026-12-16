"""Use HA's form implementation with synthetic values and no network."""
import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol

from custom_components.hikvision_axpro import config_flow as flow


def _data(label):
    return flow.CONFIGURE_SCHEMA({
        flow.CONF_HOST: f"{label}.invalid",
        flow.CONF_USERNAME: f"{label}-user",
        flow.CONF_PASSWORD: f"{label}-password",
        flow.CONF_CODE: f"{label}-code",
        flow.ATTR_CODE_FORMAT: "TEXT",
        flow.CONF_ENABLED: True,
        flow.ENABLE_DEBUG_OUTPUT: True,
    })


def _handler(data):
    handler = flow.AxProOptionsFlowHandler()
    handler.hass = MagicMock()
    handler.handler = "entry-1"
    entry = SimpleNamespace(data=data, entry_id="entry-1")
    handler.hass.config_entries.async_get_known_entry.return_value = entry
    return handler, entry


def test_interleaved_forms_keep_defaults_and_schema_private():
    left, right = _data("left"), _data("right")
    first = flow._options_schema(left)
    second = flow._options_schema(right)
    assert first({}) == left
    assert second({}) == right
    with pytest.raises(vol.Invalid):
        flow.CONFIGURE_SCHEMA({})
    with pytest.raises(vol.Invalid):
        flow._options_schema({})({})


def test_options_reload_once_without_copying_credentials_or_enabling_library_logging():
    handler, entry = _handler(_data("left"))
    updated = _data("changed")
    handler.hass.async_add_executor_job = AsyncMock(return_value=True)
    with patch.object(flow.hikaxpro, "HikAxPro") as client:
        result = asyncio.run(handler.async_step_init(updated))
    assert result["data"] == {}
    client.assert_called_once_with(
        updated[flow.CONF_HOST],
        updated[flow.CONF_USERNAME],
        updated[flow.CONF_PASSWORD],
        user_level=flow.hikaxpro.USER_LEVEL_ADMIN_OPERATOR,
    )
    handler.hass.async_add_executor_job.assert_awaited_once_with(
        client.return_value.connect_or_raise
    )
    client.return_value.connect.assert_not_called()
    client.return_value.set_logging_level.assert_not_called()
    handler.hass.config_entries.async_update_entry.assert_called_once_with(entry, data=updated)
    handler.hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)


def test_failed_validation_never_logs_the_error_body_or_updates_entry(caplog):
    handler, _ = _handler(_data("left"))
    submitted = _data("private-canary")
    with (
        patch.object(flow, "validate_input", side_effect=ValueError(submitted)),
        caplog.at_level(logging.DEBUG),
    ):
        result = asyncio.run(handler.async_step_init(submitted))
    assert "private-canary" not in caplog.text
    assert result["errors"] == {"base": "unknown"}
    assert result["data_schema"]({}) == submitted
    handler.hass.config_entries.async_update_entry.assert_not_called()
    handler.hass.config_entries.async_schedule_reload.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "expected_error"),
    [
        (flow.hikaxpro.errors.LockedOut(401, retry_after=120), "account_locked"),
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
def test_typed_beta_error_in_options_preserves_submitted_form_and_saved_entry(
    failure, expected_error, caplog
):
    saved = _data("left")
    handler, entry = _handler(saved)
    submitted = _data("private-canary")

    async def run_executor(func, *args):
        return func(*args)

    handler.hass.async_add_executor_job = run_executor
    with (
        patch.object(flow.hikaxpro, "HikAxPro") as client,
        caplog.at_level(logging.DEBUG),
    ):
        client.return_value.connect_or_raise.side_effect = failure
        result = asyncio.run(handler.async_step_init(submitted))
    assert "private-canary" not in caplog.text
    assert result["type"] == "form"
    assert result["errors"] == {"base": expected_error}
    assert result["data_schema"]({}) == submitted
    assert entry.data == saved
    client.assert_called_once_with(
        submitted[flow.CONF_HOST],
        submitted[flow.CONF_USERNAME],
        submitted[flow.CONF_PASSWORD],
        user_level=flow.hikaxpro.USER_LEVEL_ADMIN_OPERATOR,
    )
    client.return_value.connect_or_raise.assert_called_once_with()
    client.return_value.connect.assert_not_called()
    handler.hass.config_entries.async_update_entry.assert_not_called()
    handler.hass.config_entries.async_schedule_reload.assert_not_called()


@pytest.mark.parametrize("schema", [flow.CONFIGURE_SCHEMA, flow.STEP_USER_DATA_SCHEMA])
def test_interval_default_and_validation(schema):
    data = {flow.CONF_HOST: "test.invalid", flow.CONF_USERNAME: "test", flow.CONF_PASSWORD: "test"}
    assert schema(data)[flow.CONF_SCAN_INTERVAL] == int(flow.SCAN_INTERVAL.total_seconds())
    for invalid in (-1, 0):
        with pytest.raises(vol.Invalid):
            schema({**data, flow.CONF_SCAN_INTERVAL: invalid})


def test_live_event_setting_is_saved_per_entry_and_can_be_turned_off():
    left, right = _data("left"), _data("right")
    for enabled in (True, False):
        handler, entry = _handler(left)
        updated = flow._options_schema(left)({flow.ENABLE_LIVE_EVENTS: enabled})
        with patch.object(flow, "validate_input", return_value={"title": "Synthetic"}):
            result = asyncio.run(handler.async_step_init(updated))
        assert result["data"] == {}
        handler.hass.config_entries.async_update_entry.assert_called_once_with(entry, data=updated)
        handler.hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)
        left = updated
        assert flow._options_schema(left)({})[flow.ENABLE_LIVE_EVENTS] is enabled
        assert flow._options_schema(right)({})[flow.ENABLE_LIVE_EVENTS] is False
