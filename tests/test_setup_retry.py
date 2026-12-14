"""Regression tests for transient connection errors during setup."""

import ast
import asyncio
import contextlib
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError


def load_setup():
    """Load the setup function without requiring a Home Assistant installation."""
    source = Path(__file__).resolve().parents[1] / "custom_components/hikvision_axpro/__init__.py"
    tree = ast.parse(source.read_text())
    setup = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_setup_entry")
    requests_import = next(n for n in tree.body if isinstance(n, ast.ImportFrom) and n.module == "requests.exceptions")
    module = ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), requests_import, setup], type_ignores=[])
    names = {
        name: name for name in (
            "CONF_HOST", "CONF_USERNAME", "CONF_PASSWORD", "CONF_ENABLED",
            "ATTR_CODE_FORMAT", "CONF_CODE", "USE_CODE_ARMING", "ALLOW_SUBSYSTEMS",
            "AUTO_BYPASS_ON_ARM", "CONF_SCAN_INTERVAL", "ENABLE_DEBUG_OUTPUT",
        )
    }
    class ConfigEntryNotReady(Exception):
        pass

    names.update(
        hikaxpro=SimpleNamespace(HikAxPro=MagicMock(), USER_LEVEL_ADMIN_OPERATOR=1),
        SCAN_INTERVAL=timedelta(seconds=30), timeout=asyncio.timeout,
        contextlib=contextlib,
        ConfigEntryNotReady=ConfigEntryNotReady,
        migrate_unique_ids=MagicMock(return_value=True),
        HikAxProDataUpdateCoordinator=MagicMock(),
    )
    exec(compile(ast.fix_missing_locations(module), str(source), "exec"), names)
    return names


@pytest.mark.parametrize("failure_step", [0, 1])
def test_requests_connection_error_causes_setup_retry(failure_step):
    names = load_setup()
    failure = RequestsConnectionError("network unreachable")
    results = ["mac", "initialized"]
    results[failure_step] = failure
    hass = SimpleNamespace(async_add_executor_job=AsyncMock(side_effect=results))
    entry = SimpleNamespace(data={key: "value" for key in (
        "CONF_HOST", "CONF_USERNAME", "CONF_PASSWORD", "CONF_ENABLED",
        "ATTR_CODE_FORMAT", "CONF_CODE", "USE_CODE_ARMING",
    )})

    with pytest.raises(names["ConfigEntryNotReady"]) as caught:
        asyncio.run(names["async_setup_entry"](hass, entry))
    assert caught.value.__cause__ is failure


@pytest.mark.parametrize("mac", [None, "", "   "])
def test_missing_panel_identity_retries_before_device_registration(mac):
    names = load_setup()
    hass = SimpleNamespace(async_add_executor_job=AsyncMock(return_value=mac))
    entry = SimpleNamespace(data={key: "value" for key in (
        "CONF_HOST", "CONF_USERNAME", "CONF_PASSWORD", "CONF_ENABLED",
        "ATTR_CODE_FORMAT", "CONF_CODE", "USE_CODE_ARMING",
    )})
    with pytest.raises(names["ConfigEntryNotReady"], match="identity"):
        asyncio.run(names["async_setup_entry"](hass, entry))
    names["HikAxProDataUpdateCoordinator"].assert_not_called()
    assert hass.async_add_executor_job.await_count == 1


@pytest.mark.parametrize("failure", [RuntimeError("platform error"), asyncio.CancelledError()])
def test_failed_forwarding_keeps_only_the_other_coordinator(failure):
    names = load_setup()
    names.update(
        asyncio=asyncio, DOMAIN="test", DATA_COORDINATOR="coordinator", PLATFORMS=[],
        migrate_invalid_entity_ids=MagicMock(),
    )
    other = {"coordinator": object()}
    hass = SimpleNamespace(
        data={"test": {"other": other}},
        async_add_executor_job=AsyncMock(side_effect=["00:11:22:33:44:55", None]),
        config_entries=SimpleNamespace(
            async_forward_entry_setups=AsyncMock(side_effect=failure)
        ),
    )
    entry = SimpleNamespace(entry_id="failing", data={key: "synthetic" for key in (
        "CONF_HOST", "CONF_USERNAME", "CONF_PASSWORD", "CONF_ENABLED",
        "ATTR_CODE_FORMAT", "CONF_CODE", "USE_CODE_ARMING",
    )})
    with pytest.raises(type(failure)):
        asyncio.run(names["async_setup_entry"](hass, entry))
    assert hass.data["test"] == {"other": other}
    hass.config_entries.async_forward_entry_setups.assert_awaited_once()
