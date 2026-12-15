"""Tests for service config_entry_id targeting and validation."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from .ha_platforms import load_platforms

component = load_platforms().coordinator
DOMAIN = component.DOMAIN
DATA_COORDINATOR = component.DATA_COORDINATOR
ServiceValidationError = component.ServiceValidationError


def _register_admin_service(hass: Any, domain: str, service: str, handler: Any) -> None:
    hass.admin_services[(domain, service)] = handler


def _coordinator_mock() -> MagicMock:
    coordinator = MagicMock()
    coordinator.async_bypass_zone = AsyncMock()
    coordinator.async_recover_bypass_zone = AsyncMock()
    coordinator.async_arm_away = AsyncMock()
    coordinator.async_arm_home = AsyncMock()
    coordinator.siren_on = AsyncMock()
    coordinator.siren_off = AsyncMock()
    coordinator.one_key_alarm_on = AsyncMock()
    coordinator.one_key_alarm_off = AsyncMock()
    return coordinator


def _make_hass(
    configured_ids: list[str],
    loaded: dict[str, MagicMock],
) -> Any:
    registered: dict[tuple[str, str], Any] = {}
    entries = [
        SimpleNamespace(entry_id=entry_id, state=component.ConfigEntryState.LOADED)
        for entry_id in configured_ids
    ]

    def _async_register(domain: str, service: str, handler: Any) -> None:
        registered[(domain, service)] = handler

    hass = SimpleNamespace(
        data={
            DOMAIN: {
                entry_id: {DATA_COORDINATOR: coord}
                for entry_id, coord in loaded.items()
            }
        },
        config_entries=SimpleNamespace(
            async_entries=MagicMock(return_value=entries),
            async_reload=AsyncMock(),
        ),
        services=SimpleNamespace(
            async_register=_async_register,
            registered=registered,
        ),
        admin_services={},
    )
    with patch.object(component, "async_register_admin_service", _register_admin_service):
        assert asyncio.run(component.async_setup(hass, {})) is True
    return hass


def _dispatch(hass: Any, service: str, data: dict[str, Any]) -> None:
    handler = hass.services.registered[(DOMAIN, service)]
    asyncio.run(handler(SimpleNamespace(data=data)))


def _assert_no_coordinator_calls(coordinators: list[MagicMock]) -> None:
    for coord in coordinators:
        assert coord.mock_calls == []


def test_omitted_single_configured_and_loaded_dispatches() -> None:
    coord_a = _coordinator_mock()
    hass = _make_hass(["entry_a"], {"entry_a": coord_a})

    _dispatch(hass, "bypass_zone", {"zone_id": 3})
    coord_a.async_bypass_zone.assert_awaited_once_with(3)

    _dispatch(hass, "one_key_alarm", {"enabled": False})
    coord_a.one_key_alarm_off.assert_awaited_once_with()


def test_explicit_id_with_multiple_entries_dispatches_only_target() -> None:
    coord_a = _coordinator_mock()
    coord_b = _coordinator_mock()
    hass = _make_hass(
        ["entry_a", "entry_b"],
        {"entry_a": coord_a, "entry_b": coord_b},
    )

    _dispatch(
        hass,
        "arm_away_with_bypass",
        {"sub_id": 2, "config_entry_id": "entry_b"},
    )

    coord_b.async_arm_away.assert_awaited_once_with(sub_id=2, with_bypass=True)
    assert coord_a.mock_calls == []


def test_explicit_loaded_id_works_when_other_entry_unloaded() -> None:
    coord_b = _coordinator_mock()
    hass = _make_hass(["entry_a", "entry_b"], {"entry_b": coord_b})

    _dispatch(
        hass,
        "control_siren",
        {"siren_id": 1, "enabled": True, "config_entry_id": "entry_b"},
    )

    coord_b.siren_on.assert_awaited_once_with(1)


@pytest.mark.parametrize(
    ("configured_ids", "loaded_keys", "data"),
    [
        # No configured entries (even if stale data exists)
        ([], ["stale"], {"zone_id": 1}),
        # Single configured entry that is unloaded
        (["entry_a"], [], {"zone_id": 1}),
        # Multiple configured, both loaded, omitted config_entry_id -> ambiguous
        (["entry_a", "entry_b"], ["entry_a", "entry_b"], {"zone_id": 1}),
        # Multiple configured, only one loaded, omitted -> must NOT pick first/only loaded
        (["entry_a", "entry_b"], ["entry_a"], {"zone_id": 1}),
        (["entry_a", "entry_b"], ["entry_b"], {"zone_id": 1}),
        # Empty / whitespace config_entry_id
        (["entry_a"], ["entry_a"], {"zone_id": 1, "config_entry_id": ""}),
        (["entry_a"], ["entry_a"], {"zone_id": 1, "config_entry_id": "   "}),
        # Wrong types
        (["entry_a"], ["entry_a"], {"zone_id": 1, "config_entry_id": None}),
        (["entry_a"], ["entry_a"], {"zone_id": 1, "config_entry_id": 123}),
        (["entry_a"], ["entry_a"], {"zone_id": 1, "config_entry_id": True}),
        (["entry_a"], ["entry_a"], {"zone_id": 1, "config_entry_id": ["entry_a"]}),
        (["entry_a"], ["entry_a"], {"zone_id": 1, "config_entry_id": {"id": "entry_a"}}),
        # Unknown ID (and stale hass.data entry not in config_entries)
        (["entry_a"], ["entry_a"], {"zone_id": 1, "config_entry_id": "unknown"}),
        (["entry_a"], ["entry_a", "stale"], {"zone_id": 1, "config_entry_id": "stale"}),
        # Configured but unloaded explicit ID
        (["entry_a"], [], {"zone_id": 1, "config_entry_id": "entry_a"}),
        (["entry_a", "entry_b"], ["entry_a"], {"zone_id": 1, "config_entry_id": "entry_b"}),
    ],
)
def test_rejections_raise_validation_error_with_zero_calls(
    configured_ids: list[str],
    loaded_keys: list[str],
    data: dict[str, Any],
) -> None:
    coordinators = {key: _coordinator_mock() for key in loaded_keys}
    hass = _make_hass(configured_ids, coordinators)

    with pytest.raises(ServiceValidationError):
        _dispatch(hass, "bypass_zone", data)

    _assert_no_coordinator_calls(list(coordinators.values()))


@pytest.mark.parametrize(
    ("service", "data", "method", "expected_args", "expected_kwargs"),
    [
        ("bypass_zone", {"zone_id": 4}, "async_bypass_zone", (4,), {}),
        ("recover_bypass_zone", {"zone_id": 4}, "async_recover_bypass_zone", (4,), {}),
        (
            "arm_away_with_bypass",
            {"sub_id": 2},
            "async_arm_away",
            (),
            {"sub_id": 2, "with_bypass": True},
        ),
        (
            "arm_home_with_bypass",
            {},
            "async_arm_home",
            (),
            {"sub_id": None, "with_bypass": True},
        ),
        ("control_siren", {"siren_id": 2, "enabled": False}, "siren_off", (2,), {}),
        ("one_key_alarm", {}, "one_key_alarm_on", (), {}),
    ],
)
def test_all_panel_services_dispatch_and_block_on_ambiguous_target(
    service: str,
    data: dict[str, Any],
    method: str,
    expected_args: tuple[Any, ...],
    expected_kwargs: dict[str, Any],
) -> None:
    coord_a = _coordinator_mock()
    coord_b = _coordinator_mock()
    ambiguous_hass = _make_hass(["entry_a", "entry_b"], {"entry_a": coord_a, "entry_b": coord_b})

    with pytest.raises(ServiceValidationError):
        _dispatch(ambiguous_hass, service, data)
    _assert_no_coordinator_calls([coord_a, coord_b])

    single_hass = _make_hass(["entry_a"], {"entry_a": coord_a})
    _dispatch(single_hass, service, data)
    getattr(coord_a, method).assert_awaited_once_with(*expected_args, **expected_kwargs)


def test_reload_and_purge_preserve_multi_entry_behavior() -> None:
    coord_a = _coordinator_mock()
    coord_b = _coordinator_mock()
    hass = _make_hass(
        ["entry_a", "entry_b"],
        {"entry_a": coord_a, "entry_b": coord_b},
    )

    asyncio.run(hass.admin_services[(DOMAIN, "reload")](SimpleNamespace(data={})))
    assert [
        call.args[0] for call in hass.config_entries.async_reload.await_args_list
    ] == ["entry_a", "entry_b"]

    def rows(registry, entry_id):
        def row(label, key, platform=DOMAIN, domain="sensor", owner=entry_id):
            return SimpleNamespace(
                domain=domain, config_entry_id=owner, platform=platform, unique_id=key,
                entity_id=f"{domain}.{entry_id}_{label}",
            )

        return [
            row("old", "Old-tamper-1"),
            row("keep", "Home-alarm-panel-signal-1"),
            row("foreign", "Home-tamper-1", platform="other"),
            row("different", "Home-tamper-1", owner="different"),
            row("current", "Home-tamper-1", domain="binary_sensor"),
        ]

    registry = MagicMock()
    with (
        patch.object(component.er, "async_get", return_value=registry),
        patch.object(component.er, "async_entries_for_config_entry", side_effect=rows),
    ):
        asyncio.run(hass.admin_services[(DOMAIN, "purge")](SimpleNamespace(data={})))

    assert [
        call.args[0] for call in registry.async_remove.call_args_list
    ] == ["sensor.entry_a_old", "sensor.entry_b_old"]


@pytest.mark.parametrize("state", ["setup_in_progress", "unload_in_progress", "setup_error"])
def test_stale_coordinator_during_transitions_is_never_used(state):
    coord = _coordinator_mock()
    hass = _make_hass(["entry_a"], {"entry_a": coord})
    hass.config_entries.async_entries.return_value[0].state = state
    with pytest.raises(ServiceValidationError):
        _dispatch(hass, "one_key_alarm", {"config_entry_id": "entry_a"})
    _assert_no_coordinator_calls([coord])


@pytest.mark.parametrize("success", [True, False])
def test_unloading_one_entry_keeps_the_other_coordinator(success):
    first, second = _coordinator_mock(), _coordinator_mock()
    hass = _make_hass(["first", "second"], {"first": first, "second": second})
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=success)
    entry, other = hass.config_entries.async_entries(DOMAIN)
    assert asyncio.run(component.async_unload_entry(hass, entry)) is success
    assert (entry.entry_id in hass.data[DOMAIN]) is (not success)
    assert hass.data[DOMAIN][other.entry_id][DATA_COORDINATOR] is second
    with pytest.raises(ServiceValidationError):
        _dispatch(hass, "bypass_zone", {"zone_id": 0})
    _dispatch(hass, "bypass_zone", {"zone_id": 0, "config_entry_id": other.entry_id})
    second.async_bypass_zone.assert_awaited_once_with(0)
    assert not first.mock_calls


@pytest.mark.parametrize(("configured", "data", "key"), [
    ([], {}, "no_panel_configured"),
    (["a", "b"], {}, "panel_target_required"),
    (["a"], {"config_entry_id": ""}, "invalid_panel_target"),
    (["a"], {"config_entry_id": "private-unknown-id"}, "unknown_panel_target"),
    (["a"], {"config_entry_id": "a"}, "panel_not_loaded"),
])
def test_localized_target_errors(configured, data, key):
    hass = _make_hass(configured, {})
    with pytest.raises(ServiceValidationError) as error:
        _dispatch(hass, "bypass_zone", {"zone_id": 0, **data})
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == key
    assert "private-unknown-id" not in str(error.value)
