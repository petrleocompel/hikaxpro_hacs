"""Tests for entity ID helpers and platform contracts."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from .ha_platforms import load_platforms

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "hikvision_axpro"

loaded = load_platforms()
entity_id = loaded.coordinator.entity_id
model = loaded.model

build_entity_id = entity_id.build_entity_id
has_invalid_object_id_chars = entity_id.has_invalid_object_id_chars
normalized_object_id = entity_id.normalized_object_id
DetectorType = model.DetectorType
zone_device_model = model.zone_device_model


def test_normalized_object_id_slugifies() -> None:
    assert normalized_object_id("AX PRO") == "ax_pro"
    assert normalized_object_id("Main-home") == "main_home"
    assert re.fullmatch(r"[a-z0-9_]+", normalized_object_id("Český ***", "Zone 7"))


def test_normalized_object_id_fallback_hash() -> None:
    result = normalized_object_id("***", fallback="")
    assert result.startswith("entity_")
    assert re.fullmatch(r"[a-z0-9_]+", result)


def test_has_invalid_object_id_chars() -> None:
    assert has_invalid_object_id_chars("sensor.AX PRO-temperature-0")
    assert has_invalid_object_id_chars("sensor.Main-home-battery-0")
    assert not has_invalid_object_id_chars("sensor.ax_pro_temperature_0")


def test_build_entity_id_shape() -> None:
    assert (
        build_entity_id("sensor", "AX PRO", "temperature", 0)
        == "sensor.ax_pro_temperature_0"
    )
    assert (
        build_entity_id("binary_sensor", "AX PRO", "magnet-shock", 8)
        == "binary_sensor.ax_pro_magnet_shock_8"
    )


def test_zone_device_model_always_str() -> None:
    assert zone_device_model("0x00001", None) == "Passive Infrared Detector"
    assert (
        zone_device_model(None, DetectorType.PIR_DETECTOR)
        == DetectorType.PIR_DETECTOR.value
    )
    assert isinstance(zone_device_model(None, DetectorType.SMOKE_DETECTOR), str)
    assert zone_device_model(None, None) == "Unknown"


@pytest.mark.parametrize(
    "filename",
    ("binary_sensor.py", "sensor.py", "switch.py"),
)
def test_platforms_do_not_assign_raw_device_name_entity_id(filename: str) -> None:
    content = (COMPONENT / filename).read_text(encoding="utf-8")
    assert "build_entity_id(" in content
    assert not re.search(
        r'self\.entity_id\s*=\s*f?["\'].*coordinator\.device_name',
        content,
    )
