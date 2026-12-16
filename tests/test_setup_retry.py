"""Regression tests for transient connection errors during setup."""

import ast
import asyncio
import contextlib
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohikvision import Unreachable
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
            "USE_AIOHIKVISION",
        )
    }
    class ConfigEntryNotReady(Exception):
        pass

    names.update(
        hikaxpro=SimpleNamespace(HikAxPro=MagicMock(), USER_LEVEL_ADMIN_OPERATOR=1),
        aiohikvision_shim=SimpleNamespace(HikAxPro=MagicMock()),
        Unreachable=Unreachable,
        SCAN_INTERVAL=timedelta(seconds=30), timeout=asyncio.timeout,
        contextlib=contextlib,
        ConfigEntryNotReady=ConfigEntryNotReady,
        HikAxProDataUpdateCoordinator=MagicMock(),
    )
    exec(compile(ast.fix_missing_locations(module), str(source), "exec"), names)
    return names


@pytest.mark.parametrize("failure_step", [0, 1])
@pytest.mark.parametrize(
    ("use_aiohikvision", "error"), [(False, RequestsConnectionError), (True, Unreachable)]
)
def test_connection_error_causes_setup_retry(failure_step, use_aiohikvision, error):
    names = load_setup()
    failure = error("network unreachable")
    results = ["mac", "initialized"]
    results[failure_step] = failure
    hass = SimpleNamespace(async_add_executor_job=AsyncMock(side_effect=results))
    entry = SimpleNamespace(data={key: "value" for key in (
        "CONF_HOST", "CONF_USERNAME", "CONF_PASSWORD", "CONF_ENABLED",
        "ATTR_CODE_FORMAT", "CONF_CODE", "USE_CODE_ARMING",
    )} | {"USE_AIOHIKVISION": use_aiohikvision})

    with pytest.raises(names["ConfigEntryNotReady"]) as caught:
        asyncio.run(names["async_setup_entry"](hass, entry))
    assert caught.value.__cause__ is failure
    assert names["aiohikvision_shim"].HikAxPro.called is use_aiohikvision
    assert names["hikaxpro"].HikAxPro.called is not use_aiohikvision
