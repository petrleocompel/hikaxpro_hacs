"""Entity paths for the zone Armed lock sensor (#208)."""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "hikvision_axpro"
PACKAGE = "hikvision_axpro_armed_test"


class _CoordinatorEntity:
    """Stand-in that keeps the coordinator and accepts state writes."""

    def __init__(self, coordinator: Any) -> None:
        self.coordinator = coordinator

    def async_write_ha_state(self) -> None:
        return None


class _BinarySensorDeviceClass:
    LOCK = "lock"


class _EntityCategory:
    DIAGNOSTIC = "diagnostic"


def _module(name: str, **attrs: Any) -> types.ModuleType:
    module = types.ModuleType(name)
    for attr, value in attrs.items():
        setattr(module, attr, value)
    return module


def _ha_stubs() -> dict[str, types.ModuleType]:
    device_registry = _module("homeassistant.helpers.device_registry")
    helpers = _module("homeassistant.helpers", device_registry=device_registry)
    return {
        "homeassistant": _module("homeassistant"),
        "homeassistant.components": _module("homeassistant.components"),
        "homeassistant.components.binary_sensor": _module(
            "homeassistant.components.binary_sensor",
            DOMAIN="binary_sensor",
            BinarySensorDeviceClass=_BinarySensorDeviceClass,
            BinarySensorEntity=type("BinarySensorEntity", (), {}),
        ),
        "homeassistant.config_entries": _module(
            "homeassistant.config_entries", ConfigEntry=object
        ),
        "homeassistant.core": _module(
            "homeassistant.core", HomeAssistant=object, callback=lambda func: func
        ),
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.device_registry": device_registry,
        "homeassistant.helpers.entity": _module(
            "homeassistant.helpers.entity", EntityCategory=_EntityCategory
        ),
        "homeassistant.helpers.entity_platform": _module(
            "homeassistant.helpers.entity_platform", AddEntitiesCallback=object
        ),
        "homeassistant.helpers.update_coordinator": _module(
            "homeassistant.helpers.update_coordinator",
            CoordinatorEntity=_CoordinatorEntity,
        ),
    }


def _load_binary_sensor() -> Any:
    """Load binary_sensor.py and the real model without Home Assistant."""
    package = _module(
        PACKAGE, __path__=[str(COMPONENT)], HikAxProDataUpdateCoordinator=object
    )
    stubs = {
        f"{PACKAGE}.const": _module(
            f"{PACKAGE}.const", DATA_COORDINATOR="coordinator", DOMAIN="hikvision_axpro"
        ),
        f"{PACKAGE}.hik_device": _module(
            f"{PACKAGE}.hik_device", HikDevice=type("HikDevice", (), {})
        ),
        f"{PACKAGE}.entity_id": _module(
            f"{PACKAGE}.entity_id",
            build_entity_id=lambda domain, device_name, *parts: (
                f"{domain}.{device_name}_{'_'.join(str(part) for part in parts)}"
            ),
        ),
        f"{PACKAGE}.host_entities": _module(
            f"{PACKAGE}.host_entities", build_host_binary_sensors=lambda *args: []
        ),
        f"{PACKAGE}.peripheral_entities": _module(
            f"{PACKAGE}.peripheral_entities",
            build_peripheral_binary_sensors=lambda *args: [],
            register_peripheral_devices=lambda *args: None,
        ),
        f"{PACKAGE}.siren_entities": _module(
            f"{PACKAGE}.siren_entities",
            build_siren_binary_sensors=lambda *args: [],
            register_siren_devices=lambda *args: None,
        ),
    }
    with patch.dict(sys.modules, {**_ha_stubs(), PACKAGE: package, **stubs}):
        importlib.import_module(f"{PACKAGE}.model")
        name = f"{PACKAGE}.binary_sensor"
        spec = importlib.util.spec_from_file_location(
            name, COMPONENT / "binary_sensor.py"
        )
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


binary_sensor = _load_binary_sensor()


def _entity(armed: bool) -> tuple[Any, Any]:
    zone = binary_sensor.Zone.from_dict(
        {
            "id": 0,
            "name": "Office Door",
            "status": "online",
            "armed": armed,
            "alarm": False,
        }
    )
    coordinator = types.SimpleNamespace(device_name="AX Hub", zones={zone.id: zone})
    return binary_sensor.HikArmedInfo(coordinator, zone, "entry"), zone


def test_armed_entity_reports_locked_when_zone_is_armed() -> None:
    """Both entity paths show off (Locked) while the zone is armed.

    Returning zone.armed directly would fail this: the lock device class
    shows on as Unlocked.
    """
    entity, zone = _entity(True)
    assert zone.armed is True
    assert entity.is_on is False
    entity._handle_coordinator_update()
    assert entity._attr_is_on is False

    zone.armed = False
    assert entity.is_on is True
    entity._handle_coordinator_update()
    assert entity._attr_is_on is True
