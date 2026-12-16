"""Consistency checks for strings.json and translations/*.json."""

from __future__ import annotations

import json
from pathlib import Path
import string
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "hikvision_axpro"
TRANSLATIONS = COMPONENT / "translations"
REFERENCE_PREFIX = "[%key:"
REQUIRED_EXCEPTION_KEYS = (
    "exceptions.invalid_code.message",
    "exceptions.no_panel_configured.message",
    "exceptions.panel_target_required.message",
    "exceptions.invalid_panel_target.message",
    "exceptions.unknown_panel_target.message",
    "exceptions.panel_not_loaded.message",
    "exceptions.registry_migration_failed.message",
)
CONFIG_ENTRY_ID_EXCEPTION_KEYS = (
    "exceptions.panel_target_required.message",
    "exceptions.invalid_panel_target.message",
    "exceptions.unknown_panel_target.message",
)


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _flatten(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Map dotted key paths to leaf values."""
    flat: dict[str, Any] = {}
    for key, value in data.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{path}."))
        else:
            flat[path] = value
    return flat


def _placeholders(text: str) -> list[str]:
    """Return sorted format field names used in a translation string."""
    return sorted(
        field_name
        for _, field_name, _, _ in string.Formatter().parse(text)
        if field_name is not None
    )


STRINGS = _flatten(_load(COMPONENT / "strings.json"))
EN = _flatten(_load(TRANSLATIONS / "en.json"))
ALL_LANGUAGES = sorted(TRANSLATIONS.glob("*.json"))
OTHER_LANGUAGES = [path for path in ALL_LANGUAGES if path.name != "en.json"]


@pytest.mark.parametrize("path", OTHER_LANGUAGES, ids=lambda path: path.name)
def test_translation_keys_match_en(path: Path) -> None:
    """Every translation has exactly the keys of en.json."""
    keys = set(_flatten(_load(path)))
    assert sorted(set(EN) - keys) == [], "missing keys"
    assert sorted(keys - set(EN)) == [], "extra keys"


def test_strings_keys_exist_in_en() -> None:
    """Non-reference keys of strings.json are present in en.json."""
    missing = sorted(
        key
        for key, value in STRINGS.items()
        if not (isinstance(value, str) and value.startswith(REFERENCE_PREFIX))
        and key not in EN
    )
    assert missing == []


def test_strings_exceptions_match_en() -> None:
    """Exception keys in strings.json match en.json."""
    strings_exceptions = sorted(k for k in STRINGS if k.startswith("exceptions."))
    en_exceptions = sorted(k for k in EN if k.startswith("exceptions."))
    assert strings_exceptions == en_exceptions


@pytest.mark.parametrize("key", REQUIRED_EXCEPTION_KEYS)
def test_required_exceptions_present_in_strings_and_en(key: str) -> None:
    """Required exception keys exist in strings.json and en.json as non-empty strings."""
    for source_name, mapping in (("strings.json", STRINGS), ("en.json", EN)):
        value = mapping.get(key)
        assert isinstance(value, str), f"{source_name} missing {key}"
        assert value.strip(), f"{source_name} has empty {key}"


def test_en_has_invalid_code_exception() -> None:
    """ServiceValidationError(translation_key="invalid_code") has a message."""
    message = EN.get("exceptions.invalid_code.message")
    assert isinstance(message, str)
    assert message.strip()


@pytest.mark.parametrize(
    "path",
    [COMPONENT / "strings.json", *ALL_LANGUAGES],
    ids=lambda path: path.name,
)
def test_all_values_non_empty(path: Path) -> None:
    """Every leaf translation value is a non-empty string."""
    flat = _flatten(_load(path))
    empty = [
        key
        for key, value in flat.items()
        if not isinstance(value, str) or not value.strip()
    ]
    assert empty == []


@pytest.mark.parametrize("path", OTHER_LANGUAGES, ids=lambda path: path.name)
def test_placeholder_parity_with_en(path: Path) -> None:
    """Every translation uses the same format placeholders as en.json."""
    translated = _flatten(_load(path))
    mismatches = {
        key: (_placeholders(EN[key]), _placeholders(translated[key]))
        for key in EN
        if key in translated and _placeholders(EN[key]) != _placeholders(translated[key])
    }
    assert mismatches == {}


@pytest.mark.parametrize(
    "path",
    [COMPONENT / "strings.json", *ALL_LANGUAGES],
    ids=lambda path: path.name,
)
def test_exceptions_have_no_placeholders_and_preserve_config_entry_id(path: Path) -> None:
    """Exception messages have no placeholders and preserve config_entry_id where instructive."""
    flat = _flatten(_load(path))
    for key in REQUIRED_EXCEPTION_KEYS:
        message = flat[key]
        assert _placeholders(message) == [], f"{path.name} {key} has format placeholders"
        assert "%s" not in message, f"{path.name} {key} has printf placeholder"
    for key in CONFIG_ENTRY_ID_EXCEPTION_KEYS:
        assert "config_entry_id" in flat[key], (
            f"{path.name} {key} must preserve literal config_entry_id"
        )


def test_live_event_detail_labels_cover_all_attributes_and_values():
    prefix = "entity.event.panel_event.state_attributes."
    required = {
        "zone_id.name", "area_id.name", "sequence.name",
        "direction.name", "direction.state.arm", "direction.state.disarm",
        "arming_mode.name", "arming_mode.state.stay", "arming_mode.state.away",
        "arming_mode.state.automatic",
    }
    for source in (STRINGS, EN):
        assert {prefix + key for key in required} <= source.keys()


@pytest.mark.parametrize("entity", ("last_zone_alarm", "zone_alarm_event"))
def test_alarm_only_entities_have_complete_labels(entity):
    prefix = f"entity.event.{entity}."
    expected = {
        "name", "state_attributes.area_id.name", "state_attributes.zone_id.name",
        "state_attributes.sequence.name", "state_attributes.event_type.state.zone_alarm_tamper",
    }
    for source in (STRINGS, EN):
        assert {k.removeprefix(prefix) for k in source if k.startswith(prefix)} == expected


@pytest.mark.parametrize("path", [COMPONENT / "strings.json", *ALL_LANGUAGES], ids=lambda p: p.name)
def test_arming_summary_labels_follow_individual_area_events(path):
    events = _load(path)["entity"]["event"]
    panel = events["panel_event"]["state_attributes"]
    summary = events["arming_summary"]["state_attributes"]
    assert summary["event_type"]["state"] == panel["direction"]["state"]
    assert summary["arming_mode"] == panel["arming_mode"]
    assert summary["sequence"] == panel["sequence"]
    assert summary["area_count"]["name"] != summary["area_ids"]["name"]


@pytest.mark.parametrize("path", [COMPONENT / "strings.json", *ALL_LANGUAGES], ids=lambda p: p.name)
def test_v3_login_and_reauth_messages(path):
    data = _load(path)
    for section in ("config", "options"):
        for key in ("account_locked", "forbidden", "unsupported", "invalid_response",
                    "device_rejected", "cannot_connect", "invalid_auth"):
            assert data[section]["error"][key].strip()
    step = data["config"]["step"]["reauth_confirm"]
    assert set(step["data"]) == {"username", "password"}
    assert step["description"].strip() and step["title"].strip()
    assert data["config"]["abort"]["reauth_successful"].strip()
