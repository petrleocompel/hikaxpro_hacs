"""Relay switch state from exDevStatus, including the wireless wall switch (#96)."""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "hikvision_axpro"
PACKAGE = "hikvision_axpro_switch_test"

# Same Output object as the 2024-02-06 log for DS-PM1-O1H-WE (Реле насос вода).
WALL_SWITCH_ON = {
    "id": 0,
    "name": "Реле насос вода",
    "status": "on",
    "charge": "normal",
    "chargeValue": 100,
    "linkage": "manualCtrl",
    "signal": 121,
    "temperature": 39,
    "subSystemList": [3],
    "relayAttrib": "wireless",
    "version": "V1.1.0",
    "deviceNo": 18,
}


class _CoordinatorEntity:
    """Stand-in for CoordinatorEntity."""

    def __init__(self, coordinator: Any, context: Any = None) -> None:
        self.coordinator = coordinator
        self.coordinator_context = context

    def async_write_ha_state(self) -> None:
        return None


class _SwitchDeviceClass:
    SWITCH = "switch"


def _module(name: str, **attrs: Any) -> types.ModuleType:
    module = types.ModuleType(name)
    for attr, value in attrs.items():
        setattr(module, attr, value)
    return module


def _ha_stubs() -> dict[str, types.ModuleType]:
    device_registry = _module(
        "homeassistant.helpers.device_registry", async_get=MagicMock()
    )
    entity_registry = _module(
        "homeassistant.helpers.entity_registry",
        async_get=MagicMock(),
        async_entries_for_config_entry=MagicMock(return_value=[]),
    )
    helpers = _module(
        "homeassistant.helpers",
        device_registry=device_registry,
        entity_registry=entity_registry,
    )

    def slugify(text: str) -> str:
        return (text or "").lower().replace(" ", "_")

    return {
        "homeassistant": _module("homeassistant"),
        "homeassistant.components": _module("homeassistant.components"),
        "homeassistant.components.switch": _module(
            "homeassistant.components.switch",
            SwitchEntity=type("SwitchEntity", (), {}),
            DOMAIN="switch",
            SwitchDeviceClass=_SwitchDeviceClass,
        ),
        "homeassistant.config_entries": _module(
            "homeassistant.config_entries", ConfigEntry=object
        ),
        "homeassistant.core": _module(
            "homeassistant.core",
            HomeAssistant=object,
            callback=lambda func: func,
        ),
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.device_registry": device_registry,
        "homeassistant.helpers.entity": _module(
            "homeassistant.helpers.entity", DeviceInfo=dict
        ),
        "homeassistant.helpers.entity_platform": _module(
            "homeassistant.helpers.entity_platform", AddEntitiesCallback=object
        ),
        "homeassistant.helpers.entity_registry": entity_registry,
        "homeassistant.helpers.update_coordinator": _module(
            "homeassistant.helpers.update_coordinator",
            CoordinatorEntity=_CoordinatorEntity,
        ),
        "homeassistant.util": _module("homeassistant.util", slugify=slugify),
    }


def _load_switch() -> tuple[types.ModuleType, types.ModuleType]:
    package = _module(
        PACKAGE, __path__=[str(COMPONENT)], HikAxProDataUpdateCoordinator=object
    )
    with patch.dict(sys.modules, {**_ha_stubs(), PACKAGE: package}):
        model = importlib.import_module(f"{PACKAGE}.model")
        importlib.import_module(f"{PACKAGE}.const")
        importlib.import_module(f"{PACKAGE}.entity_id")
        name = f"{PACKAGE}.switch"
        spec = importlib.util.spec_from_file_location(name, COMPONENT / "switch.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module, model


switch_mod, model = _load_switch()


def _coordinator(status: dict[int, Any]) -> MagicMock:
    coordinator = MagicMock()
    coordinator.device_name = "axpro"
    coordinator.mac = "001122334455"
    coordinator.relays_status = status
    return coordinator


def _output(status: str) -> Any:
    payload = dict(WALL_SWITCH_ON)
    payload["status"] = status
    return model.OutputStatusFull.from_dict(payload)


def _switch(coordinator: MagicMock) -> Any:
    conf = model.RelaySwitchConf(
        id=0, name="Реле насос вода", relay_attrib="wireless"
    )
    return switch_mod.HikRelaySwitch(coordinator, conf, "entry")


def test_wall_switch_on_payload_stays_on_across_refresh() -> None:
    """Poll status on must win over a missing or stale entity state (#96)."""
    coordinator = _coordinator({0: _output("on")})
    entity = _switch(coordinator)
    assert entity._attr_is_on is True

    coordinator.relays_status = {0: _output("on")}
    entity._handle_coordinator_update()
    assert entity._attr_is_on is True


def test_wall_switch_off_poll_clears_optimistic_on() -> None:
    """A later poll that says off replaces the optimistic on state."""
    coordinator = _coordinator({0: _output("on")})
    entity = _switch(coordinator)
    entity._attr_is_on = True

    coordinator.relays_status = {0: _output("off")}
    entity._handle_coordinator_update()
    assert entity._attr_is_on is False


def test_wall_switch_id_zero_is_not_treated_as_missing() -> None:
    """Output id 0 is this relay. A missing key clears state instead of sticking on."""
    coordinator = _coordinator({0: _output("on")})
    entity = _switch(coordinator)
    assert entity._attr_is_on is True

    entity._attr_is_on = True
    coordinator.relays_status = {}
    entity._handle_coordinator_update()
    assert entity._attr_is_on is None


def test_missing_or_unrecognized_outputs_do_not_mean_off():
    coordinator = _coordinator({})
    coordinator.last_update_success = True
    coordinator.siren_ctrl_supported = True
    coordinator.siren_control_supported = {}
    coordinator.sirens = {}
    relay = _switch(coordinator)
    siren = switch_mod.HikSirenSwitch(coordinator, 0, "entry")
    for entity in (relay, siren):
        assert entity.available is False
        assert entity._attr_is_on is None

    for status, expected in (
        ("on", True), ("unknown", None), (None, None), ("off", False),
        (model.RelayStatusEnum.NOT_RELATED, None), (model.RelayStatusEnum.ON, True),
    ):
        coordinator.relays_status = coordinator.sirens = {0: types.SimpleNamespace(status=status)}
        for entity in (relay, siren):
            entity._handle_coordinator_update()
            assert entity.available is (expected is not None)
            assert entity._attr_is_on is expected
            coordinator.last_update_success = False
            assert not entity.available
            coordinator.last_update_success = True
    coordinator.siren_control_supported[0] = False
    assert not siren.available and relay.available
