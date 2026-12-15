"""The hikvision_axpro integration."""

import asyncio
from asyncio import timeout
from collections.abc import Mapping
from datetime import timedelta
import logging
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
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady, ServiceValidationError
import homeassistant.helpers.entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    ALLOW_SUBSYSTEMS,
    AUTO_BYPASS_ON_ARM,
    CONFIG_ENTRY_VERSION,
    DATA_COORDINATOR,
    DOMAIN,
    ENABLE_DEBUG_OUTPUT,
    USE_CODE_ARMING,
)
from .entity_id import migrate_invalid_entity_ids
from .host_diagnostics import store_host_status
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
    Platform.SENSOR,
    Platform.SWITCH,
]
_LOGGER = logging.getLogger(__name__)

_CONNECTION_ERRORS = (TimeoutError, ConnectionError, RequestsConnectionError, RequestsTimeout)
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

    try:
        async with timeout(10):
            mac = await hass.async_add_executor_job(axpro.get_interface_mac_address, 1)
    except _CONNECTION_ERRORS as ex:
        raise ConfigEntryNotReady("AX Pro connection failed") from ex
    except _RESPONSE_ERRORS:
        raise ConfigEntryNotReady("Invalid AX Pro setup response") from None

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
    try:
        async with timeout(10):
            await hass.async_add_executor_job(coordinator.init_device)
    except _CONNECTION_ERRORS as ex:
        raise ConfigEntryNotReady("AX Pro connection failed") from ex
    except _RESPONSE_ERRORS:
        raise ConfigEntryNotReady("Invalid AX Pro setup response") from None
    migrate_invalid_entity_ids(hass, entry)

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {DATA_COORDINATOR: coordinator}
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except (Exception, asyncio.CancelledError):
        hass.data[DOMAIN].pop(entry.entry_id, None)
        raise

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)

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
        # The client logger is shared across entries and can emit raw sessions.
        self.debug_summary = debug_summary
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
        endpoint = self.axpro.build_url(
            f"http://{self.host}" + hikaxpro.consts.Endpoints.SystemDeviceInfo, False
        )
        response = self.axpro.make_request(endpoint, "GET", None, True)

        if response.status_code != 200:
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, "device info failed"
            )
        return xmltodict.parse(response.text)

    def init_device(self):
        """Init device information."""
        self.device_info = self._get_device_info()
        self.device_name = self.device_info["DeviceInfo"]["deviceName"]
        self.device_model = self.device_info["DeviceInfo"]["model"]
        self.load_devices()
        self.load_relays()
        self.load_host_control_capabilities()
        self._update_data()

    def load_host_control_capabilities(self) -> None:
        """Load HostControlCap (siren / one-key alarm support flags)."""
        try:
            endpoint = self.axpro.build_url(
                f"http://{self.host}" + hikaxpro.consts.Endpoints.HostCapabilities,
                True,
            )
            response = self.axpro.make_request(endpoint, "GET", None, True)
            if response.status_code != 200:
                _LOGGER.debug(
                    "HostControlCap unavailable: HTTP %s", response.status_code
                )
                return
            payload = response.json()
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
        endpoint = self.axpro.build_url(
            f"http://{self.host}" + hikaxpro.consts.Endpoints.OutputConfig, True
        )
        response = self.axpro.make_request(endpoint, "GET", None, True)

        if response.status_code != 200:
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, "output configuration failed"
            )
        return OutputConfList.from_dict(response.json())

    def load_ext_devices_status(self):
        """Load status of external devices."""
        statuses = self._load_ext_devices_status()
        if statuses is not None:
            self.relays_status = {}
            self.sirens = {}
            self.keypads = {}
            self.repeaters = {}
            self.extensions = {}
            self.remotes = _collect_remotes(statuses.ex_dev_status)
            if statuses.ex_dev_status is not None:
                if statuses.ex_dev_status.output_list is not None:
                    for item in statuses.ex_dev_status.output_list:
                        if item.output is not None and item.output.id is not None:
                            self.relays_status[item.output.id] = item.output
                if statuses.ex_dev_status.siren_list is not None:
                    for item in statuses.ex_dev_status.siren_list:
                        if item.siren is not None and item.siren.id is not None:
                            self.sirens[item.siren.id] = item.siren
                if statuses.ex_dev_status.keypad_list is not None:
                    for item in statuses.ex_dev_status.keypad_list:
                        if item.keypad is not None and item.keypad.id is not None:
                            self.keypads[item.keypad.id] = item.keypad
                if statuses.ex_dev_status.repeater_list is not None:
                    for item in statuses.ex_dev_status.repeater_list:
                        if item.repeater is not None and item.repeater.id is not None:
                            self.repeaters[item.repeater.id] = item.repeater
                if statuses.ex_dev_status.extension_list is not None:
                    for item in statuses.ex_dev_status.extension_list:
                        if (
                            item.extension_module is not None
                            and item.extension_module.id is not None
                        ):
                            self.extensions[item.extension_module.id] = (
                                item.extension_module
                            )

    def _load_ext_devices_status(self) -> ExDevStatusResponse:
        endpoint = self.axpro.build_url(
            f"http://{self.host}" + "/ISAPI/SecurityCP/status/exDevStatus", True
        )
        response = self.axpro.make_request(endpoint, "GET", None, True)

        if response.status_code != 200:
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, "exDevStatus request failed"
            )
        try:
            payload = response.json()
        except ValueError:
            _LOGGER.warning("exDevStatus response was not valid JSON")
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, "exDevStatus response was not valid JSON"
            ) from None
        return ExDevStatusResponse.from_dict(payload)

    def load_devices(self):
        """Load devices from Zone Config."""
        devices = self._load_devices()
        if devices is not None:
            self.devices = {}
            for item in devices.list:
                self.devices[item.zone.id] = item.zone

    def _load_devices(self) -> ZonesConf:
        endpoint = self.axpro.build_url(
            f"http://{self.host}" + hikaxpro.consts.Endpoints.ZonesConfig, True
        )
        response = self.axpro.make_request(endpoint, "GET", None, True)

        if response.status_code != 200:
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, "zone configuration failed"
            )
        return ZonesConf.from_dict(response.json())

    def _update_relays_status(self) -> RelayStatusSearchResponse:
        endpoint = self.axpro.build_url(
            f"http://{self.host}" + hikaxpro.consts.Endpoints.OutputStatus, True
        )
        response = self.axpro.make_request(
            endpoint,
            "POST",
            {
                "OutputCond": {
                    "searchID": "homeassistant",
                    "searchResultPosition": 1,
                    "maxResults": 50,
                    "moduleType": "localWired",
                }
            },
            True,
        )

        if response.status_code != 200:
            raise hikaxpro.errors.UnexpectedResponseCodeError(
                response.status_code, "output status failed"
            )
        return RelayStatusSearchResponse.from_dict(response.json())

    def _update_data(self) -> None:
        """Fetch data from axpro via sync functions."""
        areas, state = _area_snapshot(self.axpro.subsystem_status(), self.use_sub_systems)
        zone_response = self.axpro.zone_status()
        zone_status = ZonesResponse.from_dict(zone_response)
        zones = {}
        for zone in zone_status.zone_list:
            zones[zone.zone.id] = zone.zone
        # peripherals from exDevStatus
        devices_status = self._load_ext_devices_status()
        relays_status: dict[int, OutputStatusFull] = {}
        sirens: dict[int, Siren] = {}
        keypads: dict[int, Keypad] = {}
        repeaters: dict[int, Repeater] = {}
        extensions: dict[int, ExtensionModule] = {}
        remotes = _collect_remotes(devices_status.ex_dev_status)
        if devices_status.ex_dev_status is not None:
            ex = devices_status.ex_dev_status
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
        # Publish mandatory sections together after all three reads succeed.
        self.sub_systems = areas
        self.state = state
        self.zone_status = zone_status
        self.zones = zones
        self.relays_status = relays_status
        self.sirens = sirens
        self.keypads = keypads
        self.repeaters = repeaters
        self.extensions = extensions
        self.remotes = remotes
        _LOGGER.log(
            logging.INFO if self.debug_summary else logging.DEBUG,
            "AX Pro refresh counts areas=%d zones=%d relays=%d sirens=%d "
            "keypads=%d repeaters=%d extensions=%d remotes=%d",
            len(self.sub_systems),
            len(zones),
            len(relays_status),
            len(sirens),
            len(keypads),
            len(repeaters),
            len(extensions),
            len(remotes),
        )
        self._update_host_diagnostics()

    def _update_host_diagnostics(self) -> None:
        """Best-effort poll of host / AC / hub battery status APIs."""
        try:
            payload = self.axpro.host_status()
        except Exception:  # noqa: BLE001 - panel firmware varies
            _LOGGER.debug("host status unavailable")
            payload = None
        self.host_status, self.host_status_node = store_host_status(payload)

        try:
            endpoint = self.axpro.build_url(
                f"http://{self.host}/ISAPI/SecurityCP/status/acPowerStatus", True
            )
            response = self.axpro.make_request(endpoint, "GET", None, True)
            if response.status_code == 200:
                self.ac_power_status = response.json()
            else:
                self.ac_power_status = None
        except Exception:  # noqa: BLE001
            _LOGGER.debug("AC power status unavailable")
            self.ac_power_status = None

        try:
            endpoint = self.axpro.build_url(
                f"http://{self.host}" + hikaxpro.consts.Endpoints.BatteriesStatus,
                True,
            )
            response = self.axpro.make_request(endpoint, "GET", None, True)
            batteries: list[dict] = []
            if response.status_code == 200:
                payload = response.json()
                for item in payload.get("BatteryList") or []:
                    battery = item.get("Battery") if isinstance(item, dict) else None
                    if isinstance(battery, dict):
                        batteries.append(battery)
            self.hub_batteries = batteries
        except Exception:  # noqa: BLE001
            _LOGGER.debug("hub batteries unavailable")
            self.hub_batteries = []

    async def _async_update_data(self) -> None:
        """Fetch data from Axpro."""
        try:
            async with timeout(10):
                await self.hass.async_add_executor_job(self._update_data)
        except _CONNECTION_ERRORS:
            raise UpdateFailed("AX Pro status request failed") from None
        except _RESPONSE_ERRORS:
            raise UpdateFailed("Invalid AX Pro status response") from None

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
