"""Shared in-memory hikaxpro 3.x read-only test double helpers."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import hikaxpro


def status_error(status_code: int) -> hikaxpro.errors.UnexpectedResponseCodeError:
    """Return a typed hikaxpro 3.x HTTP error for a synthetic status code."""
    if status_code == 403:
        return hikaxpro.errors.Forbidden(status_code)
    if status_code == 404:
        return hikaxpro.errors.Unsupported(status_code)
    return hikaxpro.errors.DeviceRejected(status_code)


class FakePanelBase:
    """Shared v3 login and setup read methods with no build_url/make_request."""

    host: str
    mac: str
    calls: list[str]
    device_name: str = "private-panel"
    device_model: str = "private-model"

    def connect_or_raise(self) -> bool:
        self.calls.append("login")
        return True

    def get_interface_mac_address(self, number: int) -> str:
        assert number == 1
        self.calls.append("interface")
        return self.mac

    def device_info(self) -> str:
        self.calls.append("deviceInfo")
        return (
            f"<DeviceInfo><deviceName>{self.device_name}</deviceName>"
            f"<model>{self.device_model}</model></DeviceInfo>"
        )

    def zones_config(self) -> dict[str, Any]:
        self.calls.append("zones")
        return {"List": deepcopy(getattr(self, "zone_configs", []))}

    def outputs_config(self) -> dict[str, Any]:
        self.calls.append("outputs")
        return {}

    def host_control_capabilities(self) -> dict[str, Any]:
        self.calls.append("capabilities")
        return {"HostControlCap": {}}
