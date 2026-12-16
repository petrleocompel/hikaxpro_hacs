"""Load integration modules against isolated in-memory HA and client stubs."""

from __future__ import annotations

import enum
import importlib
import importlib.util
import re
import sys
import types
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "hikvision_axpro"


def _module(name: str, **attrs: Any) -> types.ModuleType:
    module = types.ModuleType(name)
    for attr, value in attrs.items():
        setattr(module, attr, value)
    return module


def _slugify(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return text.strip("_")


class _EntityCategory(enum.StrEnum):
    DIAGNOSTIC = "diagnostic"


class _BinarySensorDeviceClass:
    BATTERY = "battery"
    CONNECTIVITY = "connectivity"
    LOCK = "lock"
    MOTION = "motion"
    POWER = "power"
    PROBLEM = "problem"
    SAFETY = "safety"
    SOUND = "sound"
    TAMPER = "tamper"


class _SensorDeviceClass:
    ENUM = "enum"
    HUMIDITY = "humidity"
    BATTERY = "battery"
    SIGNAL_STRENGTH = "signal_strength"
    TEMPERATURE = "temperature"
    VOLTAGE = "voltage"


class _SensorStateClass:
    MEASUREMENT = "measurement"


class _SwitchDeviceClass:
    SWITCH = "switch"


class _HaEntity:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        return None

    @property
    def unique_id(self) -> str | None:
        return getattr(self, "_attr_unique_id", None)

    @property
    def entity_category(self) -> Any:
        return getattr(self, "_attr_entity_category", None)

    @property
    def name(self) -> str | None:
        return getattr(self, "_attr_name", None)


class _CoordinatorEntity:
    def __init__(self, coordinator: Any) -> None:
        self.coordinator = coordinator

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()

    def async_write_ha_state(self) -> None:
        return None


class _AlarmControlPanelState(str):
    DISARMED = "disarmed"

    def __new__(cls, value: str = "") -> _AlarmControlPanelState:
        return str.__new__(cls, value)


class _DataUpdateCoordinator:
    def __init__(self, hass: Any, logger: Any, *, name: str, update_interval: Any, config_entry=None) -> None:
        self.hass = hass
        self.logger = logger
        self.name = name
        self.update_interval = update_interval
        self.last_update_success = True


class _TranslatedError(Exception):
    def __init__(self, *args, translation_domain=None, translation_key=None):
        super().__init__(*args)
        self.translation_domain = translation_domain
        self.translation_key = translation_key


class _UnexpectedResponseCodeError(Exception):
    def __init__(self, response_code: Any, response_text: Any) -> None:
        super().__init__(
            f"Unexpected response status code {response_code} returned with message {response_text}"
        )


class _AuthenticationError(_UnexpectedResponseCodeError):
    pass


def _ha_stubs() -> dict[str, types.ModuleType]:
    device_registry = _module(
        "homeassistant.helpers.device_registry", async_get=MagicMock()
    )
    entity_registry = _module(
        "homeassistant.helpers.entity_registry",
        async_get=MagicMock(),
        async_entries_for_config_entry=MagicMock(return_value=[]),
    )
    service = _module(
        "homeassistant.helpers.service", async_register_admin_service=MagicMock()
    )
    update_coordinator = _module(
        "homeassistant.helpers.update_coordinator",
        CoordinatorEntity=_CoordinatorEntity,
        DataUpdateCoordinator=_DataUpdateCoordinator,
        UpdateFailed=type("UpdateFailed", (Exception,), {}),
    )
    helpers = _module(
        "homeassistant.helpers",
        device_registry=device_registry,
        entity_registry=entity_registry,
        service=service,
        update_coordinator=update_coordinator,
    )
    const = _module(
        "homeassistant.const",
        ATTR_CODE_FORMAT="code_format",
        CONF_CODE="code",
        CONF_ENABLED="enabled",
        CONF_HOST="host",
        CONF_PASSWORD="password",
        CONF_SCAN_INTERVAL="scan_interval",
        CONF_USERNAME="username",
        SERVICE_RELOAD="reload",
        PERCENTAGE="%",
        SIGNAL_STRENGTH_DECIBELS_MILLIWATT="dBm",
        UnitOfElectricPotential=SimpleNamespace(VOLT="V"),
        UnitOfTemperature=SimpleNamespace(CELSIUS="°C"),
        Platform=SimpleNamespace(
            ALARM_CONTROL_PANEL="alarm_control_panel",
            BINARY_SENSOR="binary_sensor",
            BUTTON="button",
            EVENT="event",
            SENSOR="sensor",
            SWITCH="switch",
        ),
    )
    requests_exc = _module(
        "requests.exceptions",
        ConnectionError=type("ConnectionError", (OSError,), {}),
        Timeout=type("Timeout", (OSError,), {}),
    )
    binary_entity = type(
        "BinarySensorEntity",
        (_HaEntity,),
        {"is_on": property(lambda self: getattr(self, "_attr_is_on", None))},
    )
    sensor_entity = type(
        "SensorEntity",
        (_HaEntity,),
        {"native_value": property(lambda self: getattr(self, "_attr_native_value", None))},
    )
    switch_entity = type(
        "SwitchEntity",
        (_HaEntity,),
        {"is_on": property(lambda self: getattr(self, "_attr_is_on", None))},
    )
    return {
        "homeassistant": _module("homeassistant"),
        "homeassistant.components": _module("homeassistant.components"),
        "homeassistant.components.alarm_control_panel": _module(
            "homeassistant.components.alarm_control_panel",
            SCAN_INTERVAL=timedelta(seconds=30),
            AlarmControlPanelState=_AlarmControlPanelState,
        ),
        "homeassistant.components.binary_sensor": _module(
            "homeassistant.components.binary_sensor",
            DOMAIN="binary_sensor",
            BinarySensorDeviceClass=_BinarySensorDeviceClass,
            BinarySensorEntity=binary_entity,
        ),
        "homeassistant.components.sensor": _module(
            "homeassistant.components.sensor",
            DOMAIN="sensor",
            SensorDeviceClass=_SensorDeviceClass,
            SensorEntity=sensor_entity,
            SensorStateClass=_SensorStateClass,
        ),
        "homeassistant.components.button": _module(
            "homeassistant.components.button",
            DOMAIN="button",
            ButtonEntity=type("ButtonEntity", (_HaEntity,), {}),
        ),
        "homeassistant.components.switch": _module(
            "homeassistant.components.switch",
            DOMAIN="switch",
            SwitchDeviceClass=_SwitchDeviceClass,
            SwitchEntity=switch_entity,
        ),
        "homeassistant.config_entries": _module(
            "homeassistant.config_entries", ConfigEntry=object,
            ConfigEntryState=SimpleNamespace(LOADED="loaded"),
        ),
        "homeassistant.const": const,
        "homeassistant.core": _module(
            "homeassistant.core",
            HomeAssistant=object,
            callback=lambda func: func,
        ),
        "homeassistant.exceptions": _module(
            "homeassistant.exceptions",
            ConfigEntryError=type("ConfigEntryError", (_TranslatedError,), {}),
            ConfigEntryAuthFailed=type("ConfigEntryAuthFailed", (Exception,), {}),
            ConfigEntryNotReady=type("ConfigEntryNotReady", (Exception,), {}),
            ServiceValidationError=type("ServiceValidationError", (_TranslatedError,), {}),
        ),
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.device_registry": device_registry,
        "homeassistant.helpers.entity": _module(
            "homeassistant.helpers.entity",
            DeviceInfo=dict,
            EntityCategory=_EntityCategory,
        ),
        "homeassistant.helpers.entity_platform": _module(
            "homeassistant.helpers.entity_platform", AddEntitiesCallback=object
        ),
        "homeassistant.helpers.entity_registry": entity_registry,
        "homeassistant.helpers.service": service,
        "homeassistant.helpers.update_coordinator": update_coordinator,
        "homeassistant.util": _module("homeassistant.util", slugify=_slugify),
        "hikaxpro": _module(
            "hikaxpro",
            HikAxPro=object,
            consts=SimpleNamespace(
                Endpoints=SimpleNamespace(
                    BatteriesStatus="/ISAPI/SecurityCP/status/batteries"
                )
            ),
            errors=SimpleNamespace(
                Unreachable=type("Unreachable", (Exception,), {}),
                AuthenticationError=_AuthenticationError,
                SessionExpired=type("SessionExpired", (_AuthenticationError,), {}),
                BadCredentials=type("BadCredentials", (_AuthenticationError,), {}),
                LockedOut=type("LockedOut", (_AuthenticationError,), {}),
                Forbidden=type("Forbidden", (_UnexpectedResponseCodeError,), {}),
                Unsupported=type("Unsupported", (_UnexpectedResponseCodeError,), {}),
                UnexpectedResponseCodeError=_UnexpectedResponseCodeError,
                IncorrectResponseContentError=type("IncorrectResponseContentError", (Exception,), {}),
            ),
        ),
        "requests": _module("requests", exceptions=requests_exc),
        "requests.exceptions": requests_exc,
        "xmltodict": _module("xmltodict", parse=MagicMock()),
    }


def load_platforms():
    """Each caller gets an isolated module graph with the real model and platforms."""
    package = "hikvision_axpro_test_platforms"
    spec = importlib.util.spec_from_file_location(
        package, COMPONENT / "__init__.py", submodule_search_locations=[str(COMPONENT)]
    )
    assert spec and spec.loader
    component = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {**_ha_stubs(), package: component}):
        spec.loader.exec_module(component)
        return SimpleNamespace(
            coordinator=component,
            model=importlib.import_module(f"{package}.model"),
            const=importlib.import_module(f"{package}.const"),
            peripheral=importlib.import_module(f"{package}.peripheral_entities"),
            binary=importlib.import_module(f"{package}.binary_sensor"),
            sensor=importlib.import_module(f"{package}.sensor"),
            button=importlib.import_module(f"{package}.button"),
            switch=importlib.import_module(f"{package}.switch"),
        )
