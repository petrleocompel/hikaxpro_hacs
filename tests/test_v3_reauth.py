"""HA reauthentication updates credentials on the original entry only."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from hikaxpro import errors
from homeassistant.config_entries import SOURCE_REAUTH

from custom_components.hikvision_axpro import config_flow as flow


@pytest.mark.parametrize(("failure", "message"), [
    (errors.LockedOut(retry_after=60), "account_locked"),
    (errors.BadCredentials(retries_left=0), "invalid_auth"),
    (errors.Unreachable(), "cannot_connect"),
    (errors.RequestTimeout(), "cannot_connect"),
    (errors.SessionExpired(), "cannot_connect"),
    (errors.Forbidden(), "forbidden"),
    (errors.Unsupported(), "unsupported"),
    (errors.DeviceRejected(500), "device_rejected"),
    (errors.IncorrectResponseContentError(), "invalid_response"),
    (RuntimeError("private-error"), "unknown"),
])
def test_reauthenticate_existing_panel(failure, message, caplog):
    handler = flow.AxProConfigFlow()
    handler.hass = MagicMock()
    handler.context = {"source": SOURCE_REAUTH, "entry_id": "panel-a"}
    original = flow.CONFIGURE_SCHEMA({
        flow.CONF_HOST: "synthetic.invalid", flow.CONF_USERNAME: "old-user",
        flow.CONF_PASSWORD: "private-old", flow.CONF_CODE: "private-code",
        flow.ENABLE_LIVE_EVENTS: True, flow.CONF_SCAN_INTERVAL: 45,
    })
    entry = SimpleNamespace(entry_id="panel-a", title="AX Pro", data=original.copy())
    registry = handler.hass.config_entries
    registry.async_get_known_entry.side_effect = {"panel-a": entry}.__getitem__
    handler.hass.async_add_executor_job = AsyncMock(side_effect=[failure, True])
    credentials = {flow.CONF_USERNAME: "new-user", flow.CONF_PASSWORD: "private-new"}
    with patch.object(flow.hikaxpro, "HikAxPro") as create:
        result = asyncio.run(handler.async_step_reauth(original))
        assert result["step_id"] == "reauth_confirm"
        create.assert_not_called()
        schema = result["data_schema"]
        assert set(map(str, schema.schema)) == set(credentials)
        with pytest.raises(vol.Invalid):
            schema({flow.CONF_USERNAME: "new-user"})
        with pytest.raises(vol.Invalid):
            schema({**credentials, flow.CONF_HOST: "other.invalid"})
        result = asyncio.run(handler.async_step_reauth_confirm(credentials))
        assert result["errors"] == {"base": message}
        registry.async_update_entry.assert_not_called()
        registry.async_schedule_reload.assert_not_called()
        assert entry.data == original
        assert create.call_count == handler.hass.async_add_executor_job.await_count == 1
        assert "private-" not in caplog.text
        result = asyncio.run(handler.async_step_reauth_confirm(credentials))
        assert result["reason"] == "reauth_successful"
        assert create.call_count == handler.hass.async_add_executor_job.await_count == 2
        create.assert_called_with("synthetic.invalid", "new-user", "private-new",
                                  user_level=flow.hikaxpro.USER_LEVEL_ADMIN_OPERATOR)
        registry.async_update_entry.assert_called_once()
        update = registry.async_update_entry.call_args.kwargs
        assert update["entry"] is entry and update["data"] == original | credentials
        registry.async_schedule_reload.assert_called_once_with("panel-a")
