# Changelog

## v4.0.0-beta.2

Second public v4 beta. See the [complete release notes and upgrade checklist](docs/RELEASE_4.0.0-beta.2.md). Upgrading from v4.0.0-beta.1 adds no breaking changes and keeps `hikaxpro==3.0.0b1`. The breaking changes below still apply when upgrading from v3.4.3.

- **feat** — Ship the icon and logo in `custom_components/hikvision_axpro/brand/` so Home Assistant 2026.3 and newer can display them.
- **fix** — Show the integration as **Hikvision Ax Pro** in Home Assistant, the Marketplace and HACS. The domain and entity IDs stay the same.
- **docs** — Explain how to install the integration and its beta versions through the Marketplace, HACS or manually.
- **docs** — Consolidate the v4 guides for [migration](docs/V4.md), [live events](docs/LIVE_EVENTS.md), [diagnostics](docs/DIAGNOSTICS.md) and [development](docs/DEVELOPMENT.md), and clarify firmware support.
- **chore** — Prepare Marketplace publication with category `security_safety.alarm_systems` and connectivity `network`, and remove the obsolete `render_readme` key from `hacs.json`.
- **chore** — Run HACS validation without ignored checks and add nightly and manual triggers, which become available once the workflow reaches the default branch.

## v4.0.0-beta.1

First public v4 beta. See the [complete release notes and upgrade checklist](docs/RELEASE_4.0.0-beta.1.md) for all changes since v3.4.3. Upgrade directly with the existing entries.

### Breaking changes from v3.4.3

- **Registry migration** — Back up Home Assistant first. Internal IDs become entry-specific. Valid entity IDs are retained. Restore the complete backup with the v3 files to roll back.
- **Zone Armed** — Reverse raw checks for this binary sensor only. Armed is now `off` (Locked) and disarmed is `on` (Unlocked).
- **Multi-panel actions** — Specify `config_entry_id` for panel services whenever multiple entries exist, including disabled ones.
- **Availability** — Check explicitly for `unavailable` and `arming`. Incomplete area data can no longer imply disarmed.

### Highlights

- **feat** — Opt in to live panel and zone events, last alarm or tamper timestamps and grouped area notifications. Polling still determines current state.
- **feat** — Add wired activity, key-fob battery and communication diagnostics, late discovery and refresh statistics.
- **fix** — Use `hikaxpro==3.0.0b1` for per-entry sign-in recovery and typed errors. Reduce routine polling to five logical reads with a sixth for AC fallback.
- **fix** — Recognize unsupported siren control through the v3 client without mistaking free text in an unrelated error for a capability.

## v4.0.0-alpha.14
- **feat** — Use [hikaxpro 3.0.0b1](docs/DIAGNOSTICS.md#login-and-recovery) for panel reads and distinguish connection failures, locked accounts and insufficient permissions.
- **feat** — Prompt for credentials on the affected entry after a login refusal. Keep existing entities, polling frequency and live event settings.
- **fix** — Stop a refresh on an authentication failure even when it occurs during an optional read.

## v4.0.0-alpha.13
- **feat** — Add an [arming and disarming summary](docs/LIVE_EVENTS.md#area-summary) per live panel for grouped area notifications. Keep individual reports and alarm events immediate.
- **docs** — Explain timing limits and include a tested local notification example.

## v4.0.0-alpha.12
- **feat** — Keep the [last alarm or tamper report](docs/LIVE_EVENTS.md#zone-notification) on the panel and matching zone when live events are enabled. Disarming preserves the report.
- **docs** — Add a local notification example and explain how unresolved zones appear in Home Assistant.

## v4.0.0-alpha.11
- **feat** — Add [zone and area IDs, arming direction and mode](docs/LIVE_EVENTS.md#event-attributes) to existing live events when confirmed by the message and panel inventory. Preserve both event types.
- **feat** — Count matched and unresolved zones and recognized actions in anonymous diagnostics after duplicate filtering.

## v4.0.0-alpha.10
- **feat** — Add opt-in [live events](docs/LIVE_EVENTS.md) for each panel, with a Home Assistant event entity, exact-repeat suppression and connection diagnostics.
- **feat** — Reopen healthy completed streams and slow down retries after failures. Keep manual tests available when live events are disabled.

## v4.0.0-alpha.9
- **feat** — Add an optional [15-minute event stream test](docs/LIVE_EVENTS.md#manual-test) and a local stop button. The original two-minute test remains available.
- **feat** — Report anonymous CID field presence, message intervals and alarm indications seen during regular polling. The sensor updates on the first observation of each message category.

## v4.0.0-alpha.8
- **feat** — Start a [short HTTP event stream test](docs/LIVE_EVENTS.md#manual-test) manually from a panel device. Inspect anonymous message counts in HA or download the entry diagnostics. The test stops automatically and leaves the alarm state and polling interval unchanged.

## v4.0.0-alpha.7
- **feat** — Show panel network and cloud connectivity, LAN IP conflicts and available signal levels from the existing host response.
- **feat** — Add a failed refresh counter and an optional refresh duration sensor. Both use local measurements.
- **feat** — Identify battery difference categories and matched reading changes in [entry diagnostics](docs/DIAGNOSTICS.md#comparing-sources). Keep both direct reads and the current polling interval.

## v4.0.0-alpha.6
- **feat** — Use the current host AC reading when valid. A normal refresh takes five logical reads, with a sixth when standalone AC data is needed.
- **feat** — Include per-section error categories and matching changes in battery and peripheral readings in [diagnostics](docs/DIAGNOSTICS.md#polling-and-power). The direct peripheral and battery reads remain active.

## v4.0.0-alpha.5
- **feat** — Show generic Activity for confirmed local wired zones on the existing zone device. Missing or conflicting data makes the sensor unavailable.
- **feat** — Distinguish missing, invalid and failed AC reads in [diagnostics](docs/DIAGNOSTICS.md#polling-and-power) while preserving the power sensor's fallback.
- **feat** — Track refresh successes, failures, average times and source comparisons per entry until reload. No additional panel reads are required.

## v4.0.0-alpha.4
- **fix** — Discard timed-out or cancelled refreshes. Stop between requests and prevent overlapping status reads on the same coordinator.
- **feat** — Include the duration and logical read count of the latest successful refresh in per-entry diagnostics.
- **fix** — Report connection errors from the client in both configuration forms and omit transport error details from setup tracebacks.
- **feat** — Check copied Home Assistant registry files for v4 migration conflicts offline. See the [preflight instructions](docs/V4.md#check-copied-registries).

## v4.0.0-alpha.3
- **fix** — Read keypad, repeater, extension, siren and hub battery diagnostics from the current snapshot. Reject ambiguous battery IDs and percentages outside 0–100.
- **fix** — Show missing zone readings and unknown relay or siren switch states as unavailable. Keep valid zero and false readings and recover when data returns.
- **feat** — Discover new zones, optional measurements, peripheral diagnostics and hub batteries during a successful refresh without reloading the entry.
- **fix** — Use the initial coordinator snapshot across all five platforms without requesting another refresh during setup.
- **feat** — Include a comparison of AC, hub battery and peripheral status sources in diagnostics. The integration keeps all six status reads and omits the compared values from the report.
- **test** — Exercise two same-name panels in the HA state machine and run offline checks on Home Assistant 2025.12.5 and 2026.2.3.

## v4.0.0-alpha.2
- **fix** — Show unavailable for missing area data and report arming transitions. Restore individual area entities after a successful refresh, including areas absent at startup.
- **fix** — Allow Home Assistant to retry setup after malformed initial status data without exposing the response.
- **feat** — Download a per-entry diagnostic summary with refresh health and device counts from memory.
- **fix** — Keep options defaults local to each form, validate the polling interval and avoid duplicating credentials in options on save.
- **fix** — Replace raw response and device logs with summaries. The logging option applies to one entry and leaves the shared client logger alone.
- **feat** — Localize panel selection errors and the registry setup error in all nine languages.

## v4.0.0-alpha.1
- **breaking change**: migrate entities keyed by the panel name to a per-entry registry key. Back up Home Assistant before upgrading. Keep existing config entries. See the [upgrade and rollback guide](docs/V4.md).
- **breaking change**: panel services require an explicit `config_entry_id` when multiple panels are configured, even if only one is currently loaded. The action editor lists AX Pro entries for selection.
- **fix**: refuse conflicting registry changes before writing, preserve valid entity IDs and limit legacy cleanup to integration-owned entries.
- **fix**: retry setup when the panel returns an empty interface identity and reject calls to entries still loading or unloading.
- **fix**: omit the submitted options form from debug logs.

## v3.5.0
- **breaking change**: the zone Armed diagnostic now reports `off` for Locked (armed) and `on` for Unlocked (disarmed). Reverse raw state checks for this sensor in automations, templates and triggers before upgrading (#226). Alarm panel states are unchanged.
- **fix**: mark the Armed diagnostic unavailable if the zone or its armed flag disappears and recover on the next valid update.
- **feat**: show a low-battery diagnostic for each detected remote using the existing peripheral status request.
- **fix**: isolate malformed remote records and omit raw peripheral responses from diagnostics and errors.
- **fix**: retain the optional local output channel in peripheral status without changing relay identifiers.

## v3.4.5
- **fix**: read nested `AlarmHostStatus.HostStatus` and keep the host summary unavailable unless health is explicit
- **feat**: add host fault-count and tamper diagnostics when the panel provides them
- **fix**: read documented `ACPowerStatus.connect` and fall back to `HostStatus.ACConnect` without another request

## v3.4.4
- **fix**: accept `accessModuleType` `eightWiredZone` from DS-PM1-I8O2-WE expanders (#220)

## v3.4.3
- **fix**: retry setup when the panel is temporarily unreachable through requests

## v3.4.2
- **fix**: ask for the code when arming if "Use code for arming" is enabled (`code_arm_required` was hard-coded to `False`) (#217)
- **fix**: a wrong code now raises a translated `ServiceValidationError` instead of silently doing nothing
- **fix**: apply options right after saving them (the entry was never reloaded: `update_listener` was defined but not registered)
- **fix**: add missing translations (auto-bypass option, options-flow host / errors, invalid code error) for all languages and fix inconsistent wording in existing translations

## v3.4.1
- **fix**: bump `hikaxpro` to 2.3.1 — stop unbounded 401 reconnect recursion / null-safe session login / Set-Cookie parsing (#212)

## v3.4.0
- **feat**: PIR / motion detector zones expose `binary_sensor` Motion (`device_class: motion`) from zone status `trigger` (#170)

## v3.3.2
- **feat**: one-key / panic alarm via `HostControlCap.isSptOneKeyAlarmCtrl` — service `one_key_alarm`, panel buttons when supported (#160, #164)
- **feat**: load `HostControlCap` at setup; hide per-siren control switches when `isSptSirenCtrl` is false

## v3.3.1
- **fix**: accept `relatedKeypadNo` as a list (RS485 R3 wireless zones) and `accessModuleType` `RS485R3WirelessRecv` #203

## v3.2.0
- **fix**: use `_attr_device_class` so temperature unit conversion works (#139)
- **fix**: relay ON/OFF state from exDevStatus string status (#195)
- **fix**: register battery-low binary and charge diagnostic sensors (#181, #197)
- **fix**: avoid reading unset `_attr_device_class` on peripheral/siren status sensors (HA Entity CachedProperties crash)
- **feat**: siren / keypad / repeater / extension entities from exDevStatus (#33, #178, #14, #36)
- **feat**: host / AC power / hub battery diagnostics (#14, #181)
- **feat**: opt-in auto-bypass and arm-with-bypass services (#176, #97)
- **feat**: capability-gated local siren control (#44, #160)
- **docs**: [alertStream research notes](docs/DEVELOPMENT.md#event-stream) (#143)

## v3.1.1
- **fix**: slugify entity IDs and migrate invalid registry entries for HA 2026.x (#190, #194)
- **fix**: pass device registry `model` as a string (never `DetectorType`) (#198)
- **fix**: drop redundant `requests` requirement from manifest (#200)

## v3.1.0
- **feat**: HA 2025.12 compliance #162

## v3.0.0
BREAKING CHANGE: Binary sensors!! Correct separation and initialization of binary sensors. 
Old entities can be removed via "Action / service" -> `hikvision_axpro.purge`.
Can break automations, dashboards or anything connected to "binary sensors" as:
- magnet
- magnet shock
- magnet open
- magnet tilt
- tamper
- bypass
- armed
- alarm
- stay away
- is via repeater
- battery low


BREAKING CHANGE: subsystem IDs are changing due conflict of multi "instance" conflict 
Can break automations, dashboards or anything connected to "SubSystems IDs"


----

- **feat**: Purge admin service - for removing invalid sensors registered previously as sensors #91
- **feat**: Binary sensors migrated from sensors #91
- **feat**: add Wireless heat Detector #14
- **fix**: HA 2025.5 compliance #159
- **fix**: detector type missing "MotionSensor" #149
- **fix**: alarm_state instead of state for AlarmControlPanelEntities #137
- **fix**: battery device class attribute missing #145
- **fix**: translations strings.json  
- **doc**: README, FAQ about arming and installer user
- **fix**: deprecation warnings for alarm states @uvera #136 #137
- **fix**: subsystem - duplicate IDs  
- **chore**: remove Deprecated option to use internal API lib

## v2.3.0
- **feat**: implementation of "X-Userlevel" header to prevent "installer account" conflict #108 #132

## v2.2.2
- **fix**: Sensor magnet sensors type classes change to `SAFETY` to match documentation and remove unused entity descriptions #133

## v2.2.1
- **fix**: Magnet shock status error #131

## v2.2.0
- **fix**: magnet presence value
- **fix**: limit magnets sensors to be present only when system is sending presence value
- **feat**: show detector type if model is missing
- **feat**: low battery binary sensor
 
## v2.1.6
- **fix**: adding sensors during initialisation

## v2.1.5
- **fix**: version display fix `v2.1.5` #121

## v2.1.4
- **fix**: crash on parsing `related_pircam` #120

## v2.1.3
- **fix**: compatibility with 2024.6.x #118

## v2.1.2
- **fix**: add `wirelessDoublePIRDetector` #114

## v2.1.1
- **fix**: `Zone`, `AMMode` model parse #94

## v2.1.0
- **feat**: hikaxpro update to 2.2.0 #56

## v2.0.3
- **fix**: invalid missing model number for `Wireless CO Detector` #14

## v2.0.2
- **fix**: add missing model name `Wireless CO Detector` #14

## v2.0.1
- **fix**: undocumented accessModuleType `transmitter` #55

## v2.0.0

> From version 2.0.0 configuration option "AXHub" is no more needed, currently being kept for later internal debug purposes.
> Should not be used until told for debug.

- **refactor**: use native attrs
- **feat**: loading of devices from configuration
- **fix**: add missing "Wireless Dual-Tech Detector" 
- **fix**: area initialization + updates 
- **fix**: missing detectorType
- **fix**: Separate Area Arm/Disarm 
- **fix**: a lot models fixes
- **fix**: AXHub internal lib
- **fix**: runtime errors unknown types fixes 
- **fix**: runtime errors, missing enum values

## v1.3.1
- **fix**: (AX Hub) Arm / disarm + code support #31

## v1.3.0
- **feat**: add Status sensor entity #35

## v1.2.0
- **feat**: AX Hub - final support, debug, arm/disarm #31

## v1.1.2
- **fix**: AX Hub models `Zones` #31

## v1.1.1
- **fix**: AX Hub models `Zones` and `SubSys` #31

## v1.1.0
- **feat**: AX Hub support #31

## v1.0.6
- **fix**: AX Hub session cookie #31
- **fix**: AX Hub connect logging #31

## v1.0.5
- **fix**: AX Hub connect logging #31
- **fix**: AX Hub connect URL encoding #31

## v1.0.4
- **fix**: Session Capabilities AX Hub call with auth #31
- **chore**: convert CRLF to LF
- **chore**: gitignore
- **chore**: test runner and test requirements

## v1.0.3
- **fix**: areas arming/disarming and updates #32

## v1.0.2
- **fix**: safe get session data for AXHub #31

## v1.0.1
- **fix**: more logging for AXHub #31

## v1.0.0
- **BREAKING CHANGE**: icons and correct state of magnets - invert state of magnets to match presence #27
- **feat**: add internal API lib - `AXHub` #31
- **fix**: missing undocumented `AccessModuleType` `inputMainZone` #14
- **chore**: Update `README.md`

## v0.10.0
- **feat**: implementation of multiple areas
  - subsystem arm/disarm
  - opt-in using subsystems
  - README.md update

## v0.9.2
- **fix**: remove logging debug

## v0.9.1
- **fix**: missing state of `Arming`

## v0.9.0
- **feat**: add `Wireless Smoke Detector`

## v0.8.2
- **fix**: Zone model init mixup
- **fix**: python deprecations

## v0.8.1
- **fix**: not requiring optional params of Zone

## v0.8.0
- **feat**: add sensors `entity description`

## v0.7.0
- **feat**: add more sensor types
- **feat**: add `Wireless Magnet Shock Detector`

## v0.6.4
- **fix**: add missing `AccessModuleType`
- **fix**: crash on parsing enums

## v0.6.3
- **fix**: add missing services.yaml
- **fix**: manifest.json order, dependencies, issue tracker

## v0.6.2
- **fix**: sensor.py typo

## v0.6.1
- **fix**: invalid info provided by sensors

## v0.6.0
- **feat**: add detail info `Armed`, `Alarm`, `Stay away`, `Is via repeater`

## v0.5.2
- **fix**: missing slim magnetic contact sensor init

## v0.5.1
- **fix**: manifest version
- **fix**: invalid status attribute

## v0.5.0
- **feat**: add lang `sl` @DejanBukovec
- **feat**: add lang `cs`
- **feat**: add detail info `Battery`, `Signal`, `Tamper`, `Bypass`
- **feat**: add `Slim Magnetic Contact`, `Wireless PIR CAM Detector` support
- **fix**: init of platform

## v0.4.1
- **fix**: missing await in init
- **fix**: type conversion safety
- **fix**: add missing zone type `Delay`

## v0.4.0
- **feat**: added sensors loading
- **feat**: added support for temperatures of sensors
- **feat**: added support for magnetic sensors
- **feat**: added support for humidity sensors
- **fix**: multiple instances support
- **fix**: load of name and model of system
