"""Config flow for hikvision_axpro integration."""
from copy import copy
import logging
from typing import Any

import voluptuous as vol

import hikaxpro

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import HomeAssistantError
from homeassistant.const import (
    CONF_CODE,
    CONF_ENABLED,
    ATTR_CODE_FORMAT,
    CONF_HOST,
    CONF_USERNAME,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
)
from homeassistant.components.alarm_control_panel import SCAN_INTERVAL

from . import CONNECTION_ERRORS
from .const import (
    ALLOW_SUBSYSTEMS,
    AUTO_BYPASS_ON_ARM,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    ENABLE_DEBUG_OUTPUT,
    ENABLE_LIVE_EVENTS,
    USE_CODE_ARMING,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(CONF_ENABLED, default=False): bool,
        vol.Optional(ATTR_CODE_FORMAT, default="NUMBER"): vol.In(["TEXT", "NUMBER"]),
        vol.Optional(CONF_CODE, default=""): str,
        vol.Optional(USE_CODE_ARMING, default=False): bool,
        vol.Required(
            CONF_SCAN_INTERVAL, default=int(SCAN_INTERVAL.total_seconds())
        ): vol.All(int, vol.Range(min=1)),
        vol.Optional(ALLOW_SUBSYSTEMS, default=False): bool,
        vol.Optional(ENABLE_LIVE_EVENTS, default=False): bool,
        vol.Optional(AUTO_BYPASS_ON_ARM, default=False): bool,
    }
)


CONFIGURE_SCHEMA = STEP_USER_DATA_SCHEMA.extend(
    {vol.Optional(ENABLE_DEBUG_OUTPUT, default=False): bool}
)


def _options_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Keep saved values local to this form, including on validation retries."""
    fields = {}
    for marker, validator in CONFIGURE_SCHEMA.schema.items():
        field = copy(marker)
        if field.schema in defaults:
            field.default = vol.default_factory(defaults[field.schema])
        fields[field] = validator
    return vol.Schema(fields)


class AxProHub:
    """Helper class for validation and setup ops."""

    def __init__(
        self, host: str, username: str, password: str, hass: HomeAssistant
    ) -> None:
        self.host = host
        self.username = username
        self.password = password
        self.axpro = hikaxpro.HikAxPro(
            host,
            username,
            password,
            user_level=hikaxpro.USER_LEVEL_ADMIN_OPERATOR,
        )
        self.hass = hass

    async def authenticate(self) -> bool:
        """Check the provided credentials by connecting to ax pro."""
        return await self.hass.async_add_executor_job(self.axpro.connect_or_raise)


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Validate the user input allows us to connect.

    Data has the keys from STEP_USER_DATA_SCHEMA with values provided by the user.
    """

    if data[CONF_ENABLED]:
        if data[ATTR_CODE_FORMAT] is None or (
            data[ATTR_CODE_FORMAT] != "NUMBER" and data[ATTR_CODE_FORMAT] != "TEXT"
        ):
            raise InvalidCodeFormat

        if (
            data[CONF_CODE] is None
            or data[CONF_CODE] == ""
            or (data[ATTR_CODE_FORMAT] == "NUMBER" and not str.isdigit(data[CONF_CODE]))
        ):
            raise InvalidCode

    hub = AxProHub(data[CONF_HOST], data[CONF_USERNAME], data[CONF_PASSWORD], hass)
    error_cls: type[HomeAssistantError] | None = None
    try:
        authenticated = await hub.authenticate()
    except hikaxpro.errors.LockedOut:
        error_cls = AccountLocked
    except hikaxpro.errors.BadCredentials:
        error_cls = InvalidAuth
    except hikaxpro.errors.SessionExpired:
        error_cls = CannotConnect
    except hikaxpro.errors.Forbidden:
        error_cls = Forbidden
    except hikaxpro.errors.Unsupported:
        error_cls = Unsupported
    except hikaxpro.errors.DeviceRejected:
        error_cls = DeviceRejected
    except hikaxpro.errors.IncorrectResponseContentError:
        error_cls = InvalidResponse
    except CONNECTION_ERRORS:
        error_cls = CannotConnect
    else:
        if not authenticated:
            raise InvalidAuth
        return {"title": f"Hikvision_axpro_{data['host']}"}
    # Raise outside the handler so the capabilities URL, username, and any
    # client details are not attached to the form error through its context.
    raise error_cls


async def _validate_for_form(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Validate form input and map typed failures to localized form errors."""
    try:
        info = await validate_input(hass, user_input)
    except Exception as err:  # pylint: disable=broad-except
        for error_type, error_key in _FORM_ERRORS:
            if isinstance(err, error_type):
                return None, {"base": error_key}
        _LOGGER.error("Unable to validate AX Pro configuration")
        return None, {"base": "unknown"}
    return info, {}


class AxProConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for hikvision_axpro."""

    VERSION = CONFIG_ENTRY_VERSION

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Get options flow for this handler."""
        return AxProOptionsFlowHandler()

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        """Wait for an explicit submission before trying any credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None) -> FlowResult:
        """Update only the credentials of the entry that requested reauthentication."""
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            credentials = {key: user_input[key] for key in (CONF_USERNAME, CONF_PASSWORD)}
            _, errors = await _validate_for_form(self.hass, {**entry.data, **credentials})
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates=credentials)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({
                vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
                vol.Required(CONF_PASSWORD): str,
            }),
            errors=errors,
        )

    async def async_step_user(self, user_input=None) -> FlowResult:
        """Handle the initial step."""
        if user_input is None:
            return self.async_show_form(
                step_id="user", data_schema=STEP_USER_DATA_SCHEMA
            )

        info, errors = await _validate_for_form(self.hass, user_input)
        if not errors and info is not None:
            return self.async_create_entry(title=info["title"], data=user_input)

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )


class AxProOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options flow for AxPro integration."""

    async def async_step_init(self, user_input=None):
        """Manage basic options."""
        defaults = self.config_entry.data.copy()
        defaults.update(user_input or {})

        if user_input is None:
            return self.async_show_form(
                step_id="init",
                data_schema=_options_schema(defaults),
            )

        info, errors = await _validate_for_form(self.hass, user_input)
        if not errors and info is not None:
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data=user_input,
            )
            # Settings are read from entry.data at setup: reload to apply them.
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            # The integration reads entry.data. Never duplicate secrets in options.
            return self.async_create_entry(title=info["title"], data={})

        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(defaults),
            errors=errors,
        )


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect."""


class InvalidAuth(HomeAssistantError):
    """Error to indicate there is invalid auth."""


class AccountLocked(HomeAssistantError):
    """Error to indicate the account or client is locked out."""


class Forbidden(HomeAssistantError):
    """Error to indicate the account lacks required permissions."""


class Unsupported(HomeAssistantError):
    """Error to indicate the panel does not support a required operation."""


class InvalidResponse(HomeAssistantError):
    """Error to indicate the panel returned a malformed response."""


class DeviceRejected(HomeAssistantError):
    """Error to indicate the panel rejected the login request."""


class InvalidCodeFormat(HomeAssistantError):
    """Error to indicate code format is wrong."""


class InvalidCode(HomeAssistantError):
    """Error to indicate the code is in wrong format."""


_FORM_ERRORS: tuple[tuple[type[HomeAssistantError], str], ...] = (
    (AccountLocked, "account_locked"),
    (InvalidAuth, "invalid_auth"),
    (Forbidden, "forbidden"),
    (Unsupported, "unsupported"),
    (InvalidResponse, "invalid_response"),
    (DeviceRejected, "device_rejected"),
    (CannotConnect, "cannot_connect"),
    (InvalidCodeFormat, "invalid_code_format"),
    (InvalidCode, "invalid_code"),
)
