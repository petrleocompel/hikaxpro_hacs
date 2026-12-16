"""The hikvision_axpro integration."""

import asyncio
from asyncio import timeout
from collections.abc import Mapping
from datetime import timedelta
import logging
from threading import Lock
from time import monotonic_ns
from xml.parsers.expat import ExpatError

import hikaxpro
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import Timeout as RequestsTimeout
import xmltodict

from homeassistant.components.alarm_control_panel import (
    SCAN_INTERVAL,
    AlarmControlPanelState,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import (
    ATTR_CODE_FORMAT,
    CONF_CODE,
    CONF_ENABLED,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    SERVICE_RELOAD,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady, ServiceValidationError,
)
import homeassistant.helpers.entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    ALLOW_SUBSYSTEMS,
    AUTO_BYPASS_ON_ARM,
    CONFIG_ENTRY_VERSION,
    DATA_COORDINATOR,
    DATA_LIVE,
    DATA_LIVE_TASK,
    DATA_STREAM,
    DOMAIN,
    ENABLE_DEBUG_OUTPUT,
    ENABLE_LIVE_EVENTS,
    USE_CODE_ARMING,
)
from .entity_id import migrate_invalid_entity_ids
from .host_diagnostics import AC_SOURCE_INVALID, classify_ac_sources, store_host_status
from .live_stream import LiveStream
from .model import (
    Arming,
    ExDevStatus,
    ExDevStatusResponse,
    ExtensionModule,
    JSONResponseStatus,
    Keypad,
    OutputConfList,
    OutputStatusFull,
    RelayStatusSearchResponse,
    RelaySwitchConf,
    Remote,
    Repeater,
    Siren,
    Status,
    SubSys,
    Zone,
    ZoneConfig,
    ZonesConf,
    ZonesResponse,
    combined_alarm_state,
)
from .poll_comparison import COMPARISON_DIFFERENT, battery_differences, compare_poll_sources
from .poll_errors import classify_error
from .poll_statistics import PollStatistics
from .refresh import StatusRead, StatusSnapshot
from .stream_observation import StreamObservation
from .registry_migration import is_obsolete_zone_sensor, migrate_unique_ids


def _collect_remotes(ex_dev_status: ExDevStatus | None) -> dict[int, Remote]:
    """Index remotes already present on an ExDevStatus payload."""
    remotes: dict[int, Remote] = {}
    if ex_dev_status is None or ex_dev_status.remote_list is None:
        return remotes
    for item in ex_dev_status.remote_list:
        remote = item.remote
        if remote is None or remote.id is None:
            continue
        remotes[remote.id] = remote
    return remotes


PLATFORMS: list[Platform] = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.SENSOR,
    Platform.SWITCH,
]
_LOGGER = logging.getLogger(__name__)

CONNECTION_ERRORS = (
    TimeoutError, ConnectionError, RequestsConnectionError, RequestsTimeout,
    hikaxpro.errors.Unreachable,
)
_LOGIN_REFUSALS = (hikaxpro.errors.BadCredentials, hikaxpro.errors.LockedOut)
# The wire models use assertions for type checks. Client exceptions may
# include a full response, so never expose them as HA error messages.
_RESPONSE_ERRORS = (
    AssertionError, KeyError, TypeError, ValueError, ExpatError,
    hikaxpro.errors.UnexpectedResponseCodeError,
    hikaxpro.errors.IncorrectResponseContentError,
)


def _area_snapshot(
    payload: object, separate_areas: bool
) -> tuple[dict[int, SubSys], AlarmControlPanelState | None]:
    """Keep good areas, but never infer a disarm from missing status."""
    rows = payload.get("SubSysList") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return {}, None
    areas: dict[int, SubSys] = {}
    duplicates = set()
    malformed = False
    triggered = False
    for row in rows:
        try:
            area = SubSys.from_dict(row["SubSys"])
        except (KeyError, TypeError, ValueError, AssertionError):
            malformed = True
            continue
        if not area.enabled:
            continue
        triggered |= area.alarm
        if area.id in areas:
            duplicates.add(area.id)
        areas[area.id] = area
    for area_id in duplicates:
        del areas[area_id]

    if triggered:
        return areas, AlarmControlPanelState.TRIGGERED
    selected = [area for area in areas.values() if not separate_areas or area.id == 1]
    if malformed or duplicates or not selected:
        return areas, None
    # Retain the existing priority for known armed states.
    status = combined_alarm_state(selected)
    if status == "disarmed":
        if any(area.arming is None for area in selected):
            return areas, None
        if any(area.arming == Arming.ARMING for area in selected):
            return areas, AlarmControlPanelState.ARMING
    return areas, AlarmControlPanelState(status)


async def async_setup(hass: HomeAssistant, config: ConfigEntry):
    """Set up the hikvision_axpro integration component."""
    hass.data.setdefault(DOMAIN, {})

    async def _handle_reload(service):
        """Handle reload service call."""
        _LOGGER.info("Service %s.reload called: reloading integration", DOMAIN)

        current_entries = hass.config_entries.async_entries(DOMAIN)

        reload_tasks = [
            hass.config_entries.async_reload(entry.entry_id)
            for entry in current_entries
        ]

        await asyncio.gather(*reload_tasks)

    async def _handle_purge(service):
        """Remove only obsolete AX Pro zone sensors owned by configured entries."""
        registry = er.async_get(hass)
        for config in hass.config_entries.async_entries(DOMAIN):
            for row in er.async_entries_for_config_entry(registry, config.entry_id):
                if is_obsolete_zone_sensor(row, config.entry_id):
                    registry.async_remove(row.entity_id)

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_RELOAD,
        _handle_reload,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "purge",
        _handle_purge,
    )

    async def _service_bypass_zone(call):
        zone_id = int(call.data["zone_id"])
        coordinator = _coordinator_for_service(hass, call)
        await coordinator.async_bypass_zone(zone_id)

    async def _service_recover_bypass_zone(call):
        zone_id = int(call.data["zone_id"])
        coordinator = _coordinator_for_service(hass, call)
        await coordinator.async_recover_bypass_zone(zone_id)

    async def _service_arm_away_with_bypass(call):
        coordinator = _coordinator_for_service(hass, call)
        sub_id = call.data.get("sub_id")
        await coordinator.async_arm_away(sub_id=sub_id, with_bypass=True)

    async def _service_arm_home_with_bypass(call):
        coordinator = _coordinator_for_service(hass, call)
        sub_id = call.data.get("sub_id")
        await coordinator.async_arm_home(sub_id=sub_id, with_bypass=True)

    hass.services.async_register(DOMAIN, "bypass_zone", _service_bypass_zone)
    hass.services.async_register(
        DOMAIN, "recover_bypass_zone", _service_recover_bypass_zone
    )
    hass.services.async_register(
        DOMAIN, "arm_away_with_bypass", _service_arm_away_with_bypass
    )
    hass.services.async_register(
        DOMAIN, "arm_home_with_bypass", _service_arm_home_with_bypass
    )

    async def _service_control_siren(call):
        coordinator = _coordinator_for_service(hass, call)
        siren_id = int(call.data["siren_id"])
        enabled = bool(call.data["enabled"])
        if enabled:
            await coordinator.siren_on(siren_id)
        else:
            await coordinator.siren_off(siren_id)

    hass.services.async_register(DOMAIN, "control_siren", _service_control_siren)

    async def _service_one_key_alarm(call):
        coordinator = _coordinator_for_service(hass, call)
        enabled = bool(call.data.get("enabled", True))
        if enabled:
            await coordinator.one_key_alarm_on()
        else:
            await coordinator.one_key_alarm_off()

    hass.services.async_register(DOMAIN, "one_key_alarm", _service_one_key_alarm)
    return True


def _coordinator_for_service(
    hass: HomeAssistant, call
) -> "HikAxProDataUpdateCoordinator":
    """Resolve one configured, fully loaded panel without guessing its identity."""
    entries = {entry.entry_id: entry for entry in hass.config_entries.async_entries(DOMAIN)}
    if "config_entry_id" not in call.data:
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_panel_configured"
            )
        if len(entries) != 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="panel_target_required"
            )
        entry = next(iter(entries.values()))
    else:
        entry_id = call.data["config_entry_id"]
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_panel_target"
            )
        if entry_id not in entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="unknown_panel_target"
            )
        entry = entries[entry_id]

    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    coordinator = entry_data.get(DATA_COORDINATOR) if isinstance(entry_data, Mapping) else None
    if entry.state is not ConfigEntryState.LOADED or coordinator is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="panel_not_loaded"
        )
    return coordinator


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate the local registry before any platform registers its entities."""
    if entry.version == CONFIG_ENTRY_VERSION:
        return True
    if entry.version != 1 or not migrate_unique_ids(hass, entry):
        return False
    hass.config_entries.async_update_entry(entry, version=CONFIG_ENTRY_VERSION, minor_version=1)
    return True


def _reauth_error(error: Exception) -> ConfigEntryAuthFailed:
    """Only explicit refusals require operator intervention."""
    if isinstance(error, hikaxpro.errors.LockedOut):
        return ConfigEntryAuthFailed("AX Pro account locked. Wait for unlock before signing in.")
    return ConfigEntryAuthFailed("AX Pro credentials rejected")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up hikvision_axpro from a config entry."""
    # HA persists config entries and registry rows on separate schedules.
    # Recover if only the schema change reached disk before an interruption.
    if not migrate_unique_ids(hass, entry):
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="registry_migration_failed"
        )

    host = entry.data[CONF_HOST]
    username = entry.data[CONF_USERNAME]
    password = entry.data[CONF_PASSWORD]
    use_code = entry.data[CONF_ENABLED]
    code_format = entry.data[ATTR_CODE_FORMAT]
    code = entry.data[CONF_CODE]
    use_code_arming = entry.data[USE_CODE_ARMING]
    use_sub_systems = entry.data.get(ALLOW_SUBSYSTEMS, False)
    auto_bypass_on_arm = entry.data.get(AUTO_BYPASS_ON_ARM, False)
    axpro = hikaxpro.HikAxPro(
        host, username, password, user_level=hikaxpro.USER_LEVEL_ADMIN_OPERATOR
    )
    update_interval: float = entry.data.get(
        CONF_SCAN_INTERVAL, SCAN_INTERVAL.total_seconds()
    )

    initial_read = StatusRead()
    try:
        # Authenticate once before the interface read. The client owns session renewal.
        async with timeout(10):
            await hass.async_add_executor_job(axpro.connect_or_raise)
            mac = await hass.async_add_executor_job(axpro.get_interface_mac_address, 1)
        if not isinstance(mac, str) or not mac.strip():
            raise ConfigEntryNotReady("Panel interface identity is unavailable")

        coordinator = HikAxProDataUpdateCoordinator(
            hass,
            axpro,
            mac,
            use_code,
            code_format,
            use_code_arming,
            code,
            update_interval,
            use_sub_systems,
            auto_bypass_on_arm=auto_bypass_on_arm,
            config_entry=entry,
            debug_summary=entry.data.get(ENABLE_DEBUG_OUTPUT, False),
        )
        async with timeout(10):
            await hass.async_add_executor_job(coordinator.init_device, initial_read)
    except _LOGIN_REFUSALS as exc:
        raise _reauth_error(exc) from None
    except hikaxpro.errors.Forbidden:
        raise ConfigEntryError("AX Pro permission denied during setup") from None
    except hikaxpro.errors.Unsupported:
        raise ConfigEntryError("Required AX Pro operation unsupported") from None
    except CONNECTION_ERRORS:
        raise ConfigEntryNotReady("AX Pro connection failed") from None
    except _RESPONSE_ERRORS:
        raise ConfigEntryNotReady("Invalid AX Pro setup response") from None
    finally:
        initial_read.stopped.set()
    migrate_invalid_entity_ids(hass, entry)

    hass.data.setdefault(DOMAIN, {})
    # Mutually exclusive modes. A manual test cannot take a second socket
    # or inject sample events into a live automation on the same entry.
    data: dict[str, object] = {DATA_COORDINATOR: coordinator}
    live = None
    observation = None
    if entry.data.get(ENABLE_LIVE_EVENTS) is True:
        live = LiveStream(coordinator)
        data[DATA_LIVE] = live
    else:
        observation = StreamObservation(hass, entry, coordinator)
        data[DATA_STREAM] = observation
    hass.data[DOMAIN][entry.entry_id] = data
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        # Start only after the EventEntity and diagnostic sensor can receive updates.
        if live is not None:
            data[DATA_LIVE_TASK] = entry.async_create_background_task(
                hass, live.run(), "AX Pro live events", eager_start=False
            )
    except (Exception, asyncio.CancelledError):
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if observation is not None:
            await observation.close()
        raise

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        data = hass.data[DOMAIN].pop(entry.entry_id)
        if task := data.get(DATA_LIVE_TASK):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if observation := data.get(DATA_STREAM):
            await observation.close()

    return unload_ok


class HikAxProDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching ax pro data."""

    axpro: hikaxpro.HikAxPro
    zone_status: ZonesResponse | None
    zones: dict[int, Zone] | None = None
    device_info: dict | None = None
    device_model: str | None = None
    device_name: str | None = None
    sub_systems: dict[int, SubSys]
    """ Zones aka devices """
    devices: dict[int, ZoneConfig]
    relays: dict[int, RelaySwitchConf]
    relays_status: dict[int, OutputStatusFull]
    sirens: dict[int, Siren]
    keypads: dict[int, Keypad]
    repeaters: dict[int, Repeater]
    extensions: dict[int, ExtensionModule]
    remotes: dict[int, Remote]
    host_status: dict | None = None
    host_status_node: dict | None = None
    ac_power_status: dict | None = None
    hub_batteries: list[dict]
    siren_control_supported: dict[int, bool]
    host_control_cap: dict | None = None
    one_key_alarm_supported: bool | None = None
    siren_ctrl_supported: bool | None = None
    use_sub_systems: bool
    auto_bypass_on_arm: bool

    def __init__(
        self,
        hass: HomeAssistant,
        axpro: hikaxpro.HikAxPro,
        mac,
        use_code,
        code_format,
        use_code_arming,
        code,
        update_interval: float,
        use_sub_systems=False,
        auto_bypass_on_arm=False,
        *,
        config_entry: ConfigEntry | None = None,
        debug_summary=False,
    ) -> None:
        """Initialize global data updater and AXPro API."""
        self.axpro = axpro
        self.state = None
        self.zone_status = None
        self.host = axpro.host
        self.mac = mac
        self.use_code = use_code
        self.code_format = code_format
        self.use_code_arming = use_code_arming
        self.code = code
        self.use_sub_systems = use_sub_systems
        self.auto_bypass_on_arm = auto_bypass_on_arm
        # Keep debug summaries local to this entry.
        self.debug_summary = debug_summary
        self.poll_comparison: dict[str, str] = {}
        self.ac_sources: dict[str, str] = {}
        self.poll_statistics = PollStatistics()
        self.read_ms: dict[str, int] = {}
        self.duration_ms: int | None = None
        self._refresh_lock = asyncio.Lock()
        self._worker_lock = Lock()
        self.sub_systems = {}
        self.devices = {}
        self.relays = {}
        self.relays_status = {}
        self.sirens = {}
        self.keypads = {}
        self.repeaters = {}
        self.extensions = {}
        self.remotes = {}
        self.host_status = None
        self.host_status_node = None
        self.ac_power_status = None
        self.hub_batteries = []
        self.siren_control_supported = {}
        self.host_control_cap = None
        self.one_key_alarm_supported = None
        self.siren_ctrl_supported = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=update_interval),
        )

    def _get_device_info(self):
        return xmltodict.parse(self.axpro.device_info())

    def init_device(self, read: StatusRead) -> None:
        """Load metadata, stopping between requests if HA abandons setup."""
        read.checkpoint()
        self.device_info = self._get_device_info()
        self.device_name = self.device_info["DeviceInfo"]["deviceName"]
        self.device_model = self.device_info["DeviceInfo"]["model"]
        read.checkpoint()
        self.load_devices()
        read.checkpoint()
        self.load_relays()
        read.checkpoint()
        self.load_host_control_capabilities()
        self._update_data(read)

    def load_host_control_capabilities(self) -> None:
        """Load HostControlCap (siren / one-key alarm support flags)."""
        try:
            payload = self.axpro.host_control_capabilities()
            cap = payload.get("HostControlCap") if isinstance(payload, dict) else None
            if not isinstance(cap, dict):
                return
            self.host_control_cap = cap
            if "isSptOneKeyAlarmCtrl" in cap:
                self.one_key_alarm_supported = bool(cap.get("isSptOneKeyAlarmCtrl"))
            if "isSptSirenCtrl" in cap:
                self.siren_ctrl_supported = bool(cap.get("isSptSirenCtrl"))
            _LOGGER.debug(
                "HostControlCap one_key=%s siren_ctrl=%s",
                self.one_key_alarm_supported,
                self.siren_ctrl_supported,
            )
        except hikaxpro.errors.AuthenticationError:
            raise
        except Exception:  # noqa: BLE001 - firmware varies
            _LOGGER.debug("HostControlCap load failed")

    def load_relays(self):
        """Load relays."""
        devices = self._load_relays()
        if devices is not None:
            self.relays = {}
            for item in devices.list or []:
                self.relays[item.output.id] = item.output

    def _load_relays(self) -> OutputConfList:
        return OutputConfList.from_dict(self.axpro.outputs_config())

    def _read_peripherals(self, read: StatusRead) -> dict:
        """Use the client's exDevStatus read and suppress any raw error body."""
        try:
            return read.call("peripherals", self.axpro.peripherals_status)
        except (
            hikaxpro.errors.AuthenticationError,
            hikaxpro.errors.Forbidden,
            hikaxpro.errors.Unsupported,
        ):
            raise
        except hikaxpro.errors.UnexpectedResponseCodeError:
            raise ValueError("exDevStatus request failed") from None
        except ValueError:
            raise ValueError("exDevStatus response was not valid JSON") from None

    def load_devices(self):
        """Load devices from Zone Config."""
        devices = self._load_devices()
        if devices is not None:
            self.devices = {}
            for item in devices.list:
                self.devices[item.zone.id] = item.zone

    def _load_devices(self) -> ZonesConf:
        return ZonesConf.from_dict(self.axpro.zones_config())

    def _update_relays_status(self) -> RelayStatusSearchResponse:
        return RelayStatusSearchResponse.from_dict(self.axpro.output_status())

    def _update_data(self, read: StatusRead | None = None) -> None:
        """Initial synchronous load before HA exposes the coordinator."""
        active = read or StatusRead()
        result = self._read_status(active)
        active.checkpoint()
        self._publish_status(result)

    def _read_status(self, read: StatusRead) -> StatusSnapshot:
        # A timed out executor job can still own the HTTP session. Never overlap it.
        if not self._worker_lock.acquire(blocking=False):
            raise TimeoutError
        try:
            return self._collect_status(read)
        finally:
            self._worker_lock.release()

    def _collect_status(self, read: StatusRead) -> StatusSnapshot:
        start = monotonic_ns()
        areas, state = _area_snapshot(
            read.call("areas", self.axpro.subsystem_status), self.use_sub_systems
        )
        zone_status = ZonesResponse.from_dict(read.call("zones", self.axpro.zone_status))
        zones = {item.zone.id: item.zone for item in zone_status.zone_list}
        peripherals = self._read_peripherals(read)
        devices_status = ExDevStatusResponse.from_dict(peripherals)
        relays_status: dict[int, OutputStatusFull] = {}
        sirens: dict[int, Siren] = {}
        keypads: dict[int, Keypad] = {}
        repeaters: dict[int, Repeater] = {}
        extensions: dict[int, ExtensionModule] = {}
        remotes = _collect_remotes(devices_status.ex_dev_status)
        # Matching raw payloads provide no usable evidence when the wire
        # parser dropped a section or skipped any of its remote records.
        comparable_peripherals = None
        if devices_status.ex_dev_status is not None:
            ex = devices_status.ex_dev_status
            remote_rows = peripherals["ExDevStatus"].get("RemoteList", [])
            if isinstance(remote_rows, list) and len(remote_rows) == len(remotes):
                comparable_peripherals = peripherals
            if ex.output_list is not None:
                for item in ex.output_list:
                    if item.output is not None and item.output.id is not None:
                        relays_status[item.output.id] = item.output
            if ex.siren_list is not None:
                for item in ex.siren_list:
                    if item.siren is not None and item.siren.id is not None:
                        sirens[item.siren.id] = item.siren
            if ex.keypad_list is not None:
                for item in ex.keypad_list:
                    if item.keypad is not None and item.keypad.id is not None:
                        keypads[item.keypad.id] = item.keypad
            if ex.repeater_list is not None:
                for item in ex.repeater_list:
                    if item.repeater is not None and item.repeater.id is not None:
                        repeaters[item.repeater.id] = item.repeater
            if ex.extension_list is not None:
                for item in ex.extension_list:
                    if (
                        item.extension_module is not None
                        and item.extension_module.id is not None
                    ):
                        extensions[item.extension_module.id] = item.extension_module
        host_failed = False
        host_invalid = False
        try:
            payload = read.call("host", self.axpro.host_status)
        except hikaxpro.errors.AuthenticationError:
            raise
        except hikaxpro.errors.IncorrectResponseContentError:
            _LOGGER.debug("host status malformed")
            payload = None
            host_invalid = True
        except Exception:  # noqa: BLE001 - optional endpoint
            _LOGGER.debug("host status unavailable")
            payload = None
            host_failed = True
        host, node = store_host_status(payload)
        ac_failed = False
        ac_invalid = False
        ac_skipped = (
            not host_failed
            and isinstance(node, dict)
            and isinstance(node.get("ACConnect"), bool)
        )
        if ac_skipped:
            ac = None
        else:
            try:
                ac = read.call("ac_power", self.axpro.ac_power_status)
            except hikaxpro.errors.AuthenticationError:
                raise
            except hikaxpro.errors.IncorrectResponseContentError:
                _LOGGER.debug("AC power status malformed")
                ac = None
                ac_invalid = True
            except Exception:  # noqa: BLE001 - optional endpoint
                _LOGGER.debug("AC power status unavailable")
                ac = None
                ac_failed = True
        battery_payload = None
        try:
            battery_payload = read.call("hub_batteries", self.axpro.batteries_status)
            if not isinstance(battery_payload, dict) or not isinstance(
                battery_payload.get("BatteryList"), list
            ):
                raise ValueError("Invalid battery list")
            batteries = [
                item["Battery"] for item in battery_payload["BatteryList"]
                if isinstance(item, dict) and isinstance(item.get("Battery"), dict)
            ]
        except hikaxpro.errors.AuthenticationError:
            raise
        except Exception as exc:  # noqa: BLE001 - optional endpoint
            read.errors["hub_batteries"] = classify_error(exc)
            _LOGGER.debug("hub batteries unavailable")
            batteries = []

        read.checkpoint()
        read.section = "refresh"
        comparison = compare_poll_sources(
            host, comparable_peripherals, battery_payload, ac, ac_skipped=ac_skipped
        )
        differences = frozenset()
        if comparison["hub_batteries"] == COMPARISON_DIFFERENT:
            try:
                differences = battery_differences(host, battery_payload)
            except RecursionError:
                # A shallow mismatch can mask deeply nested metadata in _same.
                differences = frozenset({"other"})
        ac_sources = classify_ac_sources(
            ac, payload, direct_failed=ac_failed, direct_skipped=ac_skipped,
            host_failed=host_failed,
        )
        # The v3 client rejects malformed JSON before it reaches the AC validators.
        if host_invalid:
            ac_sources["host"] = AC_SOURCE_INVALID
        if ac_invalid:
            ac_sources["direct"] = AC_SOURCE_INVALID
        return StatusSnapshot(
            sub_systems=areas, state=state, zone_status=zone_status, zones=zones,
            relays_status=relays_status, sirens=sirens, keypads=keypads,
            repeaters=repeaters, extensions=extensions, remotes=remotes,
            host_status=host, host_status_node=node, ac_power_status=ac,
            hub_batteries=batteries,
            poll_comparison=comparison,
            battery_differences=differences,
            ac_sources=ac_sources,
            read_ms=read.read_ms, duration_ms=(monotonic_ns() - start) // 1_000_000,
            optional_errors=read.errors,
        )

    def _publish_status(self, result: StatusSnapshot) -> None:
        """Publish synchronously, with no partial state while waiting for I/O."""
        self.poll_statistics.record_success(result, self.host_status, self.poll_comparison)
        self.sub_systems = result.sub_systems
        self.state = result.state
        self.zone_status = result.zone_status
        self.zones = result.zones
        self.relays_status = result.relays_status
        self.sirens = result.sirens
        self.keypads = result.keypads
        self.repeaters = result.repeaters
        self.extensions = result.extensions
        self.remotes = result.remotes
        self.host_status = result.host_status
        self.host_status_node = result.host_status_node
        self.ac_power_status = result.ac_power_status
        self.hub_batteries = result.hub_batteries
        self.poll_comparison = result.poll_comparison
        self.ac_sources = result.ac_sources
        self.read_ms = result.read_ms
        self.duration_ms = result.duration_ms
        _LOGGER.log(
            logging.INFO if self.debug_summary else logging.DEBUG,
            "AX Pro refresh counts areas=%d zones=%d relays=%d sirens=%d "
            "keypads=%d repeaters=%d extensions=%d remotes=%d",
            len(self.sub_systems), len(self.zones), len(self.relays_status),
            len(self.sirens), len(self.keypads), len(self.repeaters),
            len(self.extensions), len(self.remotes),
        )

    async def _async_update_data(self) -> None:
        """Publish a complete refresh only while its caller is still waiting."""
        read = StatusRead()
        try:
            async with timeout(10), self._refresh_lock:
                result = await self.hass.async_add_executor_job(self._read_status, read)
                self._publish_status(result)
        except Exception as exc:
            section = read.section
            # A deadline can expire while an optional read is still running.
            # Count only the timeout, never a later result from that worker.
            kind = classify_error(exc)
            if kind != "timeout":
                kind = read.errors.get(section, kind)
            self.poll_statistics.record_failure(section, kind)
            if not self.last_update_success:
                # HA suppresses listener notifications for consecutive failures.
                # The local failure counter still changes while the panel is unavailable.
                self.async_update_listeners()
            if isinstance(exc, _LOGIN_REFUSALS):
                raise _reauth_error(exc) from None
            if isinstance(exc, _RESPONSE_ERRORS):
                raise UpdateFailed("Invalid AX Pro status response") from None
            raise UpdateFailed("AX Pro status request failed") from None
        finally:
            read.stopped.set()

    async def async_arm_home(self, sub_id: int | None = None, with_bypass: bool = False):
        """Arm alarm panel in home state."""
        if with_bypass or self.auto_bypass_on_arm:
            await self.async_bypass_blocking_zones()
        is_success = await self.hass.async_add_executor_job(self.axpro.arm_home, sub_id)

        if is_success:
            await self._async_update_data()
            await self.async_request_refresh()

    async def async_arm_away(self, sub_id: int | None = None, with_bypass: bool = False):
        """Arm alarm panel in away state."""
        if with_bypass or self.auto_bypass_on_arm:
            await self.async_bypass_blocking_zones()
        is_success = await self.hass.async_add_executor_job(self.axpro.arm_away, sub_id)

        if is_success:
            await self._async_update_data()
            await self.async_request_refresh()

    async def async_disarm(self, sub_id: int | None = None):
        """Disarm alarm control panel."""
        is_success = await self.hass.async_add_executor_job(self.axpro.disarm, sub_id)

        if is_success:
            await self._async_update_data()
            await self.async_request_refresh()

    def _zones_blocking_arm(self) -> list[int]:
        """Return zone IDs that typically prevent arming when left open/triggered."""
        if not self.zones:
            return []
        blocking: list[int] = []
        for zone_id, zone in self.zones.items():
            if zone.bypassed:
                continue
            open_magnet = zone.magnet_open_status is True
            triggered = zone.status is Status.TRIGGER
            alarming = zone.alarm is True
            if open_magnet or triggered or alarming:
                blocking.append(zone_id)
        return blocking

    async def async_bypass_blocking_zones(self) -> None:
        """Bypass zones that look open/triggered before arming."""
        for zone_id in self._zones_blocking_arm():
            await self.async_bypass_zone(zone_id)

    async def async_bypass_zone(self, zone_id: int) -> bool:
        """Bypass a single zone."""
        is_success = await self.hass.async_add_executor_job(
            self.axpro.bypass_zone, zone_id
        )
        if is_success:
            await self._async_update_data()
            await self.async_request_refresh()
        return is_success

    async def async_recover_bypass_zone(self, zone_id: int) -> bool:
        """Clear bypass on a single zone."""
        is_success = await self.hass.async_add_executor_job(
            self.axpro.recover_bypass_zone, zone_id
        )
        if is_success:
            await self._async_update_data()
            await self.async_request_refresh()
        return is_success

    def _relay_call(self, relay_id: int, is_enabled: bool) -> JSONResponseStatus:
        endpoint = self.axpro.build_url(
            f"http://{self.host}"
            + hikaxpro.consts.Endpoints.OutputControl.replace("{}", str(relay_id)),
            True,
        )
        response = self.axpro.make_request(
            endpoint,
            "PUT",
            {"OutputsCtrl": {"switch": "open" if is_enabled else "close"}},
            True,
        )
        if response.status_code != 200:
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, "relay command failed"
            )
        return JSONResponseStatus.from_dict(response.json())

    async def relay_on(self, relay_id: int):
        """Turn on relay by ID."""
        response: JSONResponseStatus = await self.hass.async_add_executor_job(
            self._relay_call, relay_id, True
        )
        return response.status_code == 1

    async def relay_off(self, relay_id: int):
        """Turn off relay by ID."""
        response: JSONResponseStatus = await self.hass.async_add_executor_job(
            self._relay_call, relay_id, False
        )
        return response.status_code == 1

    def _siren_call(self, siren_id: int, is_enabled: bool) -> JSONResponseStatus:
        endpoint = self.axpro.build_url(
            f"http://{self.host}/ISAPI/SecurityCP/control/siren/{siren_id}",
            True,
        )
        response = self.axpro.make_request(
            endpoint,
            "PUT",
            {"SirenCtrl": {"switch": "open" if is_enabled else "close"}},
            True,
        )
        if response.status_code != 200:
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code,
                "notSupport" if "notSupport" in response.text else "siren command failed",
            )
        return JSONResponseStatus.from_dict(response.json())

    async def siren_on(self, siren_id: int) -> bool:
        """Turn on / open a siren by ID."""
        try:
            response: JSONResponseStatus = await self.hass.async_add_executor_job(
                self._siren_call, siren_id, True
            )
            ok = response.status_code == 1
            if ok:
                self.siren_control_supported[siren_id] = True
            return ok
        except hikaxpro.errors.UnexpectedResponseCodeError as err:
            if "notSupport" in str(err):
                self.siren_control_supported[siren_id] = False
                _LOGGER.warning(
                    "Siren control not supported by this panel/device"
                )
                return False
            raise

    async def siren_off(self, siren_id: int) -> bool:
        """Turn off / close a siren by ID."""
        try:
            response: JSONResponseStatus = await self.hass.async_add_executor_job(
                self._siren_call, siren_id, False
            )
            ok = response.status_code == 1
            if ok:
                self.siren_control_supported[siren_id] = True
            return ok
        except hikaxpro.errors.UnexpectedResponseCodeError as err:
            if "notSupport" in str(err):
                self.siren_control_supported[siren_id] = False
                _LOGGER.warning(
                    "Siren control not supported by this panel/device"
                )
                return False
            raise

    def _one_key_alarm_call(self, is_enabled: bool) -> JSONResponseStatus:
        """PUT /ISAPI/SecurityCP/control/oneKeyAlarm with OneKeyAlarm.switch."""
        endpoint = self.axpro.build_url(
            f"http://{self.host}/ISAPI/SecurityCP/control/oneKeyAlarm",
            True,
        )
        response = self.axpro.make_request(
            endpoint,
            "PUT",
            {"OneKeyAlarm": {"switch": "open" if is_enabled else "close"}},
            True,
        )
        if response.status_code != 200:
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, "one-key alarm command failed"
            )
        return JSONResponseStatus.from_dict(response.json())

    async def one_key_alarm_on(self) -> bool:
        """Trigger panel one-key / panic alarm when supported."""
        if self.one_key_alarm_supported is False:
            _LOGGER.warning("One-key alarm not supported by this panel")
            return False
        response: JSONResponseStatus = await self.hass.async_add_executor_job(
            self._one_key_alarm_call, True
        )
        ok = response.status_code == 1
        if ok:
            self.one_key_alarm_supported = True
        return ok

    async def one_key_alarm_off(self) -> bool:
        """Clear / close one-key alarm when supported."""
        if self.one_key_alarm_supported is False:
            _LOGGER.warning("One-key alarm not supported by this panel")
            return False
        response: JSONResponseStatus = await self.hass.async_add_executor_job(
            self._one_key_alarm_call, False
        )
        ok = response.status_code == 1
        if ok:
            self.one_key_alarm_supported = True
        return ok
