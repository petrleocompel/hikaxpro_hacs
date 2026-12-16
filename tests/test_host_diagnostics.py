"""Synthetic host-diagnostic regressions for nested and legacy panel payloads.

Payloads are hand-written. They are not captures from a live panel.
"""

from __future__ import annotations

import copy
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

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "hikvision_axpro"
HOST_PACKAGE = "hikvision_axpro_host_test"
COORD_PACKAGE = "hikvision_axpro_coord_test"

FAULT_HOST = {
    "tamperEvident": True,
    "ACConnect": False,
    "EzvizNetwork": "synthetic-net",
    "faultNum": 2,
}
HEALTHY_HOST = {
    "tamperEvident": False,
    "ACConnect": True,
    "EzvizNetwork": "synthetic-net",
    "faultNum": 0,
}
PANEL_B_SUPPLY = {
    "smokeDetectorPowerSupply": "synthetic-smoke-supply",
    "powerSupply": "synthetic-power",
}
ENTRY_ID = "entry-1"
DEVICE_NAME = "AX PRO"


def _siblings() -> dict[str, Any]:
    return {
        "BatteryList": [
            {"Battery": {"id": 1, "status": "full", "percent": 80, "voltage": 7}}
        ],
        "CommuniStatus": {"wired": "up", "wifi": "up", "cloud": "up"},
    }


def nested_payload(host: dict[str, Any]) -> dict[str, Any]:
    """Observed host response shape, with synthetic values only."""
    body: dict[str, Any] = {"HostStatus": dict(host)}
    body.update(_siblings())
    return {"AlarmHostStatus": body}


PANEL_A = nested_payload(FAULT_HOST)
PANEL_B = nested_payload({**FAULT_HOST, **PANEL_B_SUPPLY})
PANEL_A_HEALTHY = nested_payload(HEALTHY_HOST)
PANEL_B_HEALTHY = nested_payload({**HEALTHY_HOST, **PANEL_B_SUPPLY})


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
    POWER = "power"
    TAMPER = "tamper"


class _SensorDeviceClass:
    BATTERY = "battery"
    VOLTAGE = "voltage"


class _SensorStateClass:
    MEASUREMENT = "measurement"


class _HaEntity:
    """Enough of HA Entity for unique_id and category to come from _attr_*."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        return None

    @property
    def unique_id(self) -> str | None:
        return getattr(self, "_attr_unique_id", None)

    @property
    def entity_category(self) -> Any:
        return getattr(self, "_attr_entity_category", None)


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
    ARMED_HOME = "armed_home"
    ARMED_AWAY = "armed_away"
    TRIGGERED = "triggered"

    def __new__(cls, value: str = "") -> _AlarmControlPanelState:
        return str.__new__(cls, value)


class _DataUpdateCoordinator:
    def __init__(self, hass: Any, logger: Any, *, name: str, update_interval: Any, config_entry=None) -> None:
        self.hass = hass
        self.logger = logger
        self.name = name
        self.update_interval = update_interval
        self.last_update_success = True


class _UnexpectedResponseCodeError(Exception):
    pass


class _AuthenticationError(_UnexpectedResponseCodeError):
    pass


class _Response:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = "{}"

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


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
        UnitOfElectricPotential=SimpleNamespace(VOLT="V"),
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
            BinarySensorEntity=type("BinarySensorEntity", (_HaEntity,), {}),
        ),
        "homeassistant.components.sensor": _module(
            "homeassistant.components.sensor",
            DOMAIN="sensor",
            SensorDeviceClass=_SensorDeviceClass,
            SensorEntity=type("SensorEntity", (_HaEntity,), {}),
            SensorStateClass=_SensorStateClass,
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
            ConfigEntryError=type("ConfigEntryError", (Exception,), {}),
            ConfigEntryAuthFailed=type("ConfigEntryAuthFailed", (Exception,), {}),
            ConfigEntryNotReady=type("ConfigEntryNotReady", (Exception,), {}),
            ServiceValidationError=type("ServiceValidationError", (Exception,), {}),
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


def _load_modules() -> tuple[Any, Any, Any]:
    package = _module(
        HOST_PACKAGE,
        __path__=[str(COMPONENT)],
        HikAxProDataUpdateCoordinator=object,
    )
    spec = importlib.util.spec_from_file_location(
        COORD_PACKAGE,
        COMPONENT / "__init__.py",
        submodule_search_locations=[str(COMPONENT)],
    )
    assert spec and spec.loader
    coordinator_module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {**_ha_stubs(), HOST_PACKAGE: package}):
        diagnostics = importlib.import_module(f"{HOST_PACKAGE}.host_diagnostics")
        importlib.import_module(f"{HOST_PACKAGE}.const")
        importlib.import_module(f"{HOST_PACKAGE}.entity_id")
        entities = importlib.import_module(f"{HOST_PACKAGE}.host_entities")
        sys.modules[COORD_PACKAGE] = coordinator_module
        spec.loader.exec_module(coordinator_module)
    return diagnostics, entities, coordinator_module


diagnostics, entities, coordinator_mod = _load_modules()


def _panel_coordinator(
    payload: Any,
    *,
    ac: Any = None,
    state: str = "disarmed",
) -> SimpleNamespace:
    stored, node = diagnostics.store_host_status(payload)
    return SimpleNamespace(
        device_name=DEVICE_NAME,
        last_update_success=True,
        device_model="synthetic",
        mac="001122334455",
        host_status=stored,
        host_status_node=node,
        ac_power_status=ac,
        hub_batteries=[],
        state=state,
    )


def _by_unique_id(items: list[Any]) -> dict[str, Any]:
    return {item.unique_id: item for item in items}


@pytest.mark.parametrize(
    "payload",
    (PANEL_A, PANEL_B),
    ids=("DS-PWA96-M-WE", "DS-PWA96-M2H-WE"),
)
def test_nested_fault_replay_is_not_ok(payload: dict[str, Any]) -> None:
    """Both observed shapes keep siblings and refuse a healthy summary."""
    stored, node = diagnostics.store_host_status(payload)
    assert stored is payload
    alarm = payload["AlarmHostStatus"]
    assert "BatteryList" in alarm
    assert "CommuniStatus" in alarm
    assert node is alarm["HostStatus"]
    assert "BatteryList" not in node
    assert diagnostics.host_health_summary(payload) is None
    assert diagnostics.host_health_summary(node) == "fault"
    assert diagnostics.host_health_summary(node) != "ok"

    coordinator = _panel_coordinator(payload)
    host = entities.HikHostStatusSensor(coordinator, ENTRY_ID)
    fault = entities.HikHostFaultCountSensor(coordinator, ENTRY_ID)
    tamper = entities.HikHostTamperBinary(coordinator, ENTRY_ID)
    ac = entities.HikAcPowerBinary(coordinator, ENTRY_ID)
    assert host.native_value == "fault"
    assert fault.native_value == 2
    assert tamper.is_on is True
    assert ac.is_on is False
    host._handle_coordinator_update()
    fault._handle_coordinator_update()
    tamper._handle_coordinator_update()
    ac._handle_coordinator_update()
    assert host.available is True
    assert fault.available is True
    assert tamper.available is True
    assert ac.available is True


@pytest.mark.parametrize(
    "payload",
    (PANEL_A_HEALTHY, PANEL_B_HEALTHY),
    ids=("A-healthy", "B-healthy"),
)
def test_explicit_zero_and_false_can_be_healthy(payload: dict[str, Any]) -> None:
    node = diagnostics.extract_host_status(payload)
    assert diagnostics.host_fault_count(node) == 0
    assert diagnostics.host_tamper_evident(node) is False
    assert diagnostics.host_health_summary(node) == "ok"
    assert diagnostics.ac_power_is_on(None, node) is True


@pytest.mark.parametrize(
    ("host", "summary", "fault", "tamper"),
    (
        ({"faultNum": 0}, None, 0, None),
        ({"tamperEvident": False}, None, None, False),
        ({"faultNum": 0, "tamperEvident": False}, "ok", 0, False),
        ({"faultNum": 0, "tamperEvident": True}, "tamper", 0, True),
        ({"faultNum": 2, "tamperEvident": False}, "fault", 2, False),
        ({"faultNum": 0.0, "tamperEvident": False}, "ok", 0, False),
        ({"faultNum": None, "tamperEvident": False}, None, None, False),
        ({"faultNum": True, "tamperEvident": False}, None, None, False),
        ({"faultNum": "2", "tamperEvident": False}, None, None, False),
        ({"faultNum": -1, "tamperEvident": False}, None, None, False),
        ({"faultNum": 0, "tamperEvident": None}, None, 0, None),
        ({"faultNum": 0, "tamperEvident": "false"}, None, 0, None),
        ({"faultNum": 0, "tamperEvident": 0}, None, 0, None),
        ({"status": "ok"}, "ok", None, None),
        ({"status": "ok", "state": "fault"}, "fault", None, None),
        ({"status": "offline", "state": "ok"}, "offline", None, None),
        ({"status": "ONLINE", "workStatus": "tamper"}, "tamper", None, None),
        ({"hostStatus": "normal", "state": "offline"}, "offline", None, None),
        ({"status": "ready", "state": "fault"}, "fault", None, None),
        ({"status": "ready", "faultNum": 1}, "fault", 1, None),
        ({"status": 7}, None, None, None),
        ({"status": "OK", "faultNum": 2}, "fault", 2, None),
        ({"status": "offline", "faultNum": 2, "tamperEvident": True}, "offline", 2, True),
        ({"status": "normal", "tamperEvident": True}, "tamper", None, True),
        ({"hostStatus": "idle"}, "idle", None, None),
        ({"workStatus": "maintenance", "faultNum": 0, "tamperEvident": False}, "maintenance", 0, False),
        ({"state": "ready"}, "ready", None, None),
        ({"status": "  ", "faultNum": 0, "tamperEvident": False}, "ok", 0, False),
        ({"charge": "low", "battery": 10, "tamperEvident": True}, "tamper", None, True),
        ({}, None, None, None),
    ),
)
def test_zero_and_false_differ_from_missing(
    host: dict[str, Any],
    summary: str | None,
    fault: int | None,
    tamper: bool | None,
) -> None:
    assert diagnostics.host_health_summary(host) == summary
    assert diagnostics.host_fault_count(host) == fault
    assert diagnostics.host_tamper_evident(host) is tamper


@pytest.mark.parametrize(
    "payload",
    (
        None,
        [],
        "ok",
        5,
        {"AlarmHostStatus": "ok"},
        {"AlarmHostStatus": {"HostStatus": []}},
        {"AlarmHostStatus": {"HostStatus": "ok"}},
        {"HostStatus": "ok"},
        {"HostStatus": None},
        {"AlarmHostStatus": {"BatteryList": [], "CommuniStatus": {}}},
        {"status": {"nested": True}},
    ),
)
def test_empty_and_unexpected_payloads_are_not_healthy(payload: Any) -> None:
    stored, node = diagnostics.store_host_status(payload)
    if not isinstance(payload, dict):
        assert stored is None
    assert diagnostics.host_health_summary(node) is None
    assert diagnostics.host_health_summary(payload) != "ok"
    assert diagnostics.host_fault_count(node) is None
    assert diagnostics.host_tamper_evident(node) is None


@pytest.mark.parametrize(
    ("standalone", "host", "expected"),
    (
        ({"ACPowerStatus": {"connect": "normal"}}, {"ACConnect": False}, True),
        ({"ACPowerStatus": {"connect": "break"}}, {"ACConnect": True}, False),
        ({"ACPowerStatus": {"connect": "BREAK"}}, None, False),
        ({"ACPowerStatus": {"status": "normal"}}, None, True),
        ({"AcPowerStatus": {"status": "normal"}}, {"ACConnect": False}, True),
        ({"AcPowerStatus": {"status": "present"}}, None, True),
        ({"AcPowerStatus": {"connect": "break"}}, None, False),
        ({"status": "off"}, {"ACConnect": True}, False),
        ({"connect": "normal"}, None, True),
        ({"ACPowerStatus": {"connect": True}}, None, True),
        ({"ACPowerStatus": {"connect": "weird"}}, {"ACConnect": True}, None),
        ({"AcPowerStatus": {"status": "maybe"}}, {"ACConnect": False}, None),
        ({"status": ""}, {"ACConnect": True}, None),
        ({"ACPowerStatus": {}}, {"ACConnect": False}, False),
        ({"ACPowerStatus": "normal"}, {"ACConnect": True}, None),
        ([], {"ACConnect": True}, None),
        (None, {"ACConnect": False}, False),
        (None, {"ACConnect": True}, True),
        (None, {"ACConnect": "true"}, None),
        (None, {}, None),
        (None, None, None),
        ({}, {"ACConnect": True}, True),
    ),
)
def test_ac_spellings_and_host_fallback(
    standalone: Any, host: Any, expected: bool | None
) -> None:
    assert diagnostics.ac_power_is_on(standalone, host) is expected


def test_legacy_and_flat_host_forms() -> None:
    legacy = {"HostStatus": {"status": "offline", "faultNum": 0, "tamperEvident": False}}
    flat = {"status": "maintenance", "faultNum": 0, "tamperEvident": False}
    assert diagnostics.extract_host_status(legacy) is legacy["HostStatus"]
    assert diagnostics.host_health_summary(diagnostics.extract_host_status(legacy)) == "offline"
    assert diagnostics.extract_host_status(flat) is flat
    assert diagnostics.host_health_summary(flat) == "maintenance"


def test_entity_ids_survive_reload_and_new_diagnostics_are_separate() -> None:
    coordinator = _panel_coordinator(
        PANEL_A, ac={"ACPowerStatus": {"connect": "break"}}
    )
    first = entities.build_host_sensors(
        coordinator, ENTRY_ID
    ) + entities.build_host_binary_sensors(coordinator, ENTRY_ID)
    second = entities.build_host_sensors(
        coordinator, ENTRY_ID
    ) + entities.build_host_binary_sensors(coordinator, ENTRY_ID)
    first_ids = {(item.unique_id, item.entity_id) for item in first}
    assert first_ids == {(item.unique_id, item.entity_id) for item in second}

    by_unique_id = _by_unique_id(first)
    assert by_unique_id["entry-1-host-status"].entity_id == "sensor.ax_pro_host_status"
    assert by_unique_id["entry-1-ac-power"].entity_id == "binary_sensor.ax_pro_ac_power"
    assert (
        by_unique_id["entry-1-host-fault-count"].entity_id
        == "sensor.ax_pro_host_fault_count"
    )
    assert (
        by_unique_id["entry-1-host-tamper"].entity_id
        == "binary_sensor.ax_pro_host_tamper"
    )
    for item in (
        by_unique_id["entry-1-host-status"],
        by_unique_id["entry-1-ac-power"],
        by_unique_id["entry-1-host-fault-count"],
        by_unique_id["entry-1-host-tamper"],
    ):
        assert item.entity_category == _EntityCategory.DIAGNOSTIC
        assert not item.entity_id.startswith("alarm_control_panel.")


def test_diagnostics_ignore_alarm_panel_state() -> None:
    coordinator = _panel_coordinator(PANEL_B)
    host = entities.HikHostStatusSensor(coordinator, ENTRY_ID)
    fault = entities.HikHostFaultCountSensor(coordinator, ENTRY_ID)
    tamper = entities.HikHostTamperBinary(coordinator, ENTRY_ID)
    ac = entities.HikAcPowerBinary(coordinator, ENTRY_ID)
    before = (host.native_value, fault.native_value, tamper.is_on, ac.is_on)
    for state in ("disarmed", "armed_home", "armed_away", "triggered"):
        coordinator.state = state
        assert (host.native_value, fault.native_value, tamper.is_on, ac.is_on) == before
    assert before == ("fault", 2, True, False)


def test_optional_fields_disappear_without_raising() -> None:
    coordinator = _panel_coordinator(PANEL_A, ac={"AcPowerStatus": {"status": "normal"}})
    sensors = _by_unique_id(entities.build_host_sensors(coordinator, ENTRY_ID))
    binary = _by_unique_id(entities.build_host_binary_sensors(coordinator, ENTRY_ID))
    thinned = nested_payload({"EzvizNetwork": "synthetic-net"})
    coordinator.host_status, coordinator.host_status_node = diagnostics.store_host_status(
        thinned
    )
    coordinator.ac_power_status = {"ACPowerStatus": {"connect": "unexpected"}}
    for item in (*sensors.values(), *binary.values()):
        item._handle_coordinator_update()
    assert sensors["entry-1-host-status"].native_value is None
    assert sensors["entry-1-host-status"].available is False
    assert sensors["entry-1-host-fault-count"].native_value is None
    assert sensors["entry-1-host-fault-count"].available is False
    assert binary["entry-1-host-tamper"].is_on is None
    assert binary["entry-1-host-tamper"].available is False
    assert binary["entry-1-ac-power"].is_on is None
    assert binary["entry-1-ac-power"].available is False
    assert "BatteryList" in coordinator.host_status["AlarmHostStatus"]
    assert "CommuniStatus" in coordinator.host_status["AlarmHostStatus"]


def test_diagnostics_recover_without_reload_after_missing_initial_data() -> None:
    coordinator = _panel_coordinator(None)
    items = entities.build_host_sensors(coordinator, ENTRY_ID)
    items += entities.build_host_binary_sensors(coordinator, ENTRY_ID)
    assert len(items) == 4
    assert all(not item.available for item in items)
    coordinator.host_status, coordinator.host_status_node = diagnostics.store_host_status(
        PANEL_A_HEALTHY
    )
    for item in items:
        item._handle_coordinator_update()
        assert item.available
    coordinator.last_update_success = False
    assert all(not item.available for item in items)
    coordinator.last_update_success = True
    assert all(item.available for item in items)


def test_diagnostics_are_independent_for_same_named_panels() -> None:
    a = _panel_coordinator(PANEL_A)
    b = _panel_coordinator(PANEL_B_HEALTHY)
    b.mac = "112233445566"
    for cls in (entities.HikHostFaultCountSensor, entities.HikHostTamperBinary):
        first = cls(a, "entry-1")
        second = cls(b, "entry-2")
        assert first.unique_id != second.unique_id
        a.last_update_success = False
        assert not first.available
        assert second.available
        a.last_update_success = True
        assert first.available
        a.device_name = "Renamed"
        assert cls(a, "entry-1").unique_id == first.unique_id
        a.device_name = DEVICE_NAME


def test_false_tamper_and_zero_faults_stay_available() -> None:
    coordinator = _panel_coordinator(PANEL_A_HEALTHY)
    fault = entities.HikHostFaultCountSensor(coordinator, ENTRY_ID)
    tamper = entities.HikHostTamperBinary(coordinator, ENTRY_ID)
    fault._handle_coordinator_update()
    tamper._handle_coordinator_update()
    assert fault.native_value == 0
    assert fault.available is True
    assert tamper.is_on is False
    assert tamper.available is True


class _AxPro:
    """In-memory panel. Records every status read and never opens a socket."""

    def __init__(self) -> None:
        self.host = "192.0.2.10"
        self.calls: list[str] = []
        self.host_payload: Any = copy.deepcopy(PANEL_A)
        self.host_error: Exception | None = None
        self.ac_status = 404
        self.ac_payload: Any = None
        self.battery_status = 200
        self.battery_payload: Any = {"BatteryList": []}
        self.battery_error: Exception | None = None

    def connect_or_raise(self) -> bool:
        self.calls.append("connect_or_raise")
        return True

    def peripherals_status(self) -> dict[str, Any]:
        self.calls.append("peripherals_status")
        return {"ExDevStatus": None}

    def subsystem_status(self) -> dict[str, Any]:
        self.calls.append("subsystem_status")
        return {"SubSysList": []}

    def zone_status(self) -> dict[str, Any]:
        self.calls.append("zone_status")
        return {"ZoneList": []}

    def host_status(self) -> Any:
        self.calls.append("host_status")
        if self.host_error is not None:
            raise self.host_error
        return self.host_payload

    def ac_power_status(self) -> Any:
        self.calls.append("ac_power_status")
        if self.ac_status != 200:
            raise coordinator_mod.hikaxpro.errors.UnexpectedResponseCodeError(self.ac_status)
        return self.ac_payload

    def batteries_status(self) -> Any:
        self.calls.append("batteries_status")
        if self.battery_error is not None:
            raise self.battery_error
        if self.battery_status != 200:
            raise coordinator_mod.hikaxpro.errors.UnexpectedResponseCodeError(self.battery_status)
        return self.battery_payload


def _coordinator(axpro: _AxPro) -> Any:
    return coordinator_mod.HikAxProDataUpdateCoordinator(
        None,
        axpro,
        "001122334455",
        False,
        None,
        False,
        None,
        30,
    )


_HOST_AC_REFRESH = [
    "subsystem_status",
    "zone_status",
    "peripherals_status",
    "host_status",
    "batteries_status",
]


def test_refresh_makes_no_additional_requests() -> None:
    axpro = _AxPro()
    coordinator = _coordinator(axpro)
    coordinator._update_data()
    assert axpro.calls == _HOST_AC_REFRESH
    assert coordinator.host_status is axpro.host_payload
    alarm = coordinator.host_status["AlarmHostStatus"]
    assert coordinator.host_status_node is alarm["HostStatus"]
    assert alarm["BatteryList"][0]["Battery"]["id"] == 1
    assert alarm["CommuniStatus"]["cloud"] == "up"
    assert coordinator.ac_power_status is None
    axpro.calls.clear()
    axpro.host_payload = copy.deepcopy(PANEL_B)
    coordinator._update_data()
    assert axpro.calls == _HOST_AC_REFRESH


def test_optional_sections_can_disappear_during_refresh() -> None:
    axpro = _AxPro()
    coordinator = _coordinator(axpro)
    coordinator._update_data()
    sensors = entities.build_host_sensors(coordinator, ENTRY_ID)
    binary = entities.build_host_binary_sensors(coordinator, ENTRY_ID)
    fault = next(item for item in sensors if item.unique_id.endswith("host-fault-count"))
    tamper = next(item for item in binary if item.unique_id.endswith("host-tamper"))

    axpro.host_payload = nested_payload({"EzvizNetwork": "synthetic-net"})
    axpro.ac_status = 200
    axpro.ac_payload = {"ACPowerStatus": {"connect": "later"}}
    axpro.battery_payload = []
    coordinator._update_data()
    fault._handle_coordinator_update()
    tamper._handle_coordinator_update()
    assert fault.available is False
    assert tamper.available is False
    assert coordinator.ac_power_status["ACPowerStatus"]["connect"] == "later"
    assert coordinator.hub_batteries == []

    axpro.host_error = TimeoutError("panel gone")
    axpro.battery_error = ConnectionError("panel gone")
    axpro.ac_status = 500
    coordinator._update_data()
    assert coordinator.host_status is None
    assert coordinator.host_status_node is None
    assert coordinator.ac_power_status is None
    assert coordinator.hub_batteries == []
    fault._handle_coordinator_update()
    tamper._handle_coordinator_update()
    assert fault.native_value is None
    assert tamper.is_on is None


def test_reading_diagnostics_does_not_request_the_panel() -> None:
    axpro = _AxPro()
    coordinator = _coordinator(axpro)
    coordinator._update_data()
    calls_after_refresh = list(axpro.calls)
    host = entities.HikHostStatusSensor(coordinator, ENTRY_ID)
    ac = entities.HikAcPowerBinary(coordinator, ENTRY_ID)
    assert host.native_value == "fault"
    assert ac.is_on is False
    host._handle_coordinator_update()
    ac._handle_coordinator_update()
    assert axpro.calls == calls_after_refresh


@pytest.mark.parametrize("invalid", [None, "normal", 1, [], {"CommuniStatus": []}])
def test_communication_status_rejects_bad_sections(invalid):
    assert diagnostics.communication_values(invalid) == {}
    assert diagnostics.communication_values({
        "AlarmHostStatus": invalid, "CommuniStatus": {"wired": "normal"},
    }) == {}


@pytest.mark.parametrize("invalid", [False, 1.0, -1, 5, " 3", "03", "٣", {}, []])
def test_communication_only_exports_known_values(invalid):
    node = {
        "wifiSignal": invalid, "mobileSignal": invalid, "cloud": "normal",
        "wired": "up", "mobile": True, "wifi": "break", "SIMNum": "private",
    }
    assert diagnostics.communication_values({"CommuniStatus": node}) == {
        "cloud": True, "wifi": False,
    }
