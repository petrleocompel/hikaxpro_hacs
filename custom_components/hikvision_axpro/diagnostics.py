"""Small, allowlisted diagnostics computed from memory without I/O."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DATA_COORDINATOR, DATA_LIVE, DATA_STREAM, DOMAIN


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Report only the current entry's refresh health and inventory counts."""
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    coordinator = data.get(DATA_COORDINATOR)
    report: dict[str, Any] = {
        "schema_version": entry.version,
        "coordinator_present": coordinator is not None,
    }
    if coordinator is None:
        return report
    if live := data.get(DATA_LIVE):
        report["live_stream"] = {**live.snapshot(), "detail_counts": live.detail_counts()}
    observation = data.get(DATA_STREAM)
    if observation is not None and observation.status != "idle":
        report["event_stream"] = observation.report()
    report["last_update_success"] = coordinator.last_update_success
    report["poll_statistics"] = coordinator.poll_statistics.snapshot()
    if not coordinator.last_update_success:
        return report
    # Never serialize a config entry, device model, response or exception.
    if coordinator.duration_ms is not None:
        report["refresh"] = {
            "duration_ms": coordinator.duration_ms,
            "logical_reads": len(coordinator.read_ms),
            "read_ms": dict(coordinator.read_ms),
        }
    report["poll_comparison"] = dict(coordinator.poll_comparison)
    report["ac_sources"] = dict(coordinator.ac_sources)
    report["counts"] = {
        "areas": len(coordinator.sub_systems),
        "zones": len(coordinator.zones) if coordinator.zones is not None else None,
        "outputs": len(coordinator.relays_status),
        "sirens": len(coordinator.sirens),
        "keypads": len(coordinator.keypads),
        "repeaters": len(coordinator.repeaters),
        "extensions": len(coordinator.extensions),
        "remotes": len(coordinator.remotes),
        "hub_batteries": len(coordinator.hub_batteries),
    }
    return report
