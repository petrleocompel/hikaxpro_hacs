# Hikvision Ax Pro 4.0.0-beta.2 · Marketplace preparation and consolidated guides

**Pre-release for testing.** This release prepares the integration for the Home Assistant Marketplace and reorganizes the v4 documentation. It also includes the cumulative upgrade from [v3.4.3](https://github.com/petrleocompel/hikaxpro_hacs/releases/tag/v3.4.3). You can upgrade directly. No intermediate 3.x, alpha or beta installation is required.

> [!WARNING]
> **Back up Home Assistant before upgrading.** Include the configuration, registries, automations and matching custom integration files. Keep the existing AX Pro entries. Removing and re-adding a panel changes its identity. **Installing the old integration alone will not undo the registry migration.**

## What's new since v4.0.0-beta.1

Upgrading from [v4.0.0-beta.1](https://github.com/petrleocompel/hikaxpro_hacs/releases/tag/v4.0.0-beta.1) adds no breaking changes and no further registry migration. Polling, live events and the `hikaxpro==3.0.0b1` dependency are unchanged.

- **One display name.** Home Assistant, the Marketplace and HACS show **Hikvision Ax Pro**. The `hikvision_axpro` domain and existing entity IDs stay the same.
- **Bundled icon and logo.** The integration ships its own brand images, which Home Assistant 2026.3 and newer can display.
- **Marketplace preparation.** The manifest declares the alarm systems category and network connectivity. The repository is not yet listed in the Marketplace catalog, so add it from a link as described in the [installation guide](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/README.md#installation).
- **Clearer documentation.** The README explains [beta installation](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/README.md#beta-versions) and [firmware support](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/README.md#firmware). The preview notes are consolidated into guides for [migration](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/docs/V4.md), [live events](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/docs/LIVE_EVENTS.md), [diagnostics](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/docs/DIAGNOSTICS.md) and [development](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/docs/DEVELOPMENT.md).
- **Stricter validation.** HACS validation runs without ignored checks. Nightly and manual runs become available once the workflow reaches the default branch.

## Breaking changes from v3.4.3

1. **Zone Armed has reversed raw states.** Before upgrading from v3.4.3 or earlier, pause affected automations and review triggers, conditions, templates and dashboards. For this binary sensor only, change an armed check from `on` to `off` (Locked) and a disarmed check from `off` to `on` (Unlocked). Check the exact state. An unavailable sensor means neither. The alarm control panel, zone alarm and stay-away meanings are unchanged. If you already adjusted these checks in a 3.5.0 development build or an earlier v4 pre-release, keep them as they are.
2. **Multiple panels need an explicit target.** Set `config_entry_id` on `bypass_zone`, `recover_bypass_zone`, `arm_away_with_bypass`, `arm_home_with_bypass`, `control_siren` and `one_key_alarm` whenever more than one AX Pro entry exists, even if another entry is disabled or offline. Select the entry in the action editor. For YAML, use `{{ config_entry_id('alarm_control_panel.example') }}` in Developer Tools → Template with your own entity ID and copy the result. A single loaded panel can omit the target if it is the only configured entry.
3. **Internal IDs migrate automatically.** Config entries move from schema 1 to 2. Recognized name-based and older MAC-based sensor, switch and button keys become entry-specific. Valid `entity_id` values, custom names, disabled settings and device links are retained. The panel and area keys stay unchanged. Update external code that reads raw `unique_id` values. Invalid entity IDs may be repaired, and newly discovered entities may get a numeric suffix. Check references after restarting.
4. **Missing data can now produce `unavailable`.** An incomplete area snapshot no longer defaults to disarmed. Missing or invalid readings can make sensors and switches unavailable until the data returns. Account for `arming` transitions and avoid treating the absence of one state as proof of another.

## Upgrade checklist from v3.4.3

- Before installing, record a few entity IDs, device links and automation targets per panel. Optionally [check copies of your registries offline](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/docs/V4.md#check-copied-registries).
- Choose **v4.0.0-beta.2** in the Marketplace or HACS by following the [beta installation steps](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/README.md#beta-versions), or use the [tagged source archive](https://github.com/petrleocompel/hikaxpro_hacs/archive/refs/tags/v4.0.0-beta.2.zip). For manual installs, replace only `custom_components/hikvision_axpro` with that directory from the archive. Restart Home Assistant.
- Verify panel and area states, sensor names, disabled entities, service targets and **Failed refreshes** before re-enabling automations. Keep the default 30-second polling interval for initial testing.
- If setup reports duplicate IDs or an ambiguous battery device, stop and inspect the [migration guide](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/docs/V4.md#entity-registry). Do not purge entities or recreate the entry. To roll back, restore the complete pre-upgrade backup and matching v3 files together.

## What's new since v3.4.3

- **Optional live events per panel.** Enable **Listen for live events instead of manual tests** in the integration options. Panel events, the last zone alarm or tamper report, matching zone events and grouped area arming/disarming summaries can capture short reports between polls. Confirmed IDs, direction and mode appear when available. With listening off, you can run a two- or 15-minute observation instead.
- **Better diagnostics.** See host faults, tamper, power, network links, signal levels, key-fob low batteries and refresh failures. Enable refresh duration if needed. Per-entry diagnostic downloads use in-memory statistics without making additional panel requests.
- **Device discovery and recovery.** New zones and optional readings can appear after startup. Confirmed M2H local wired inputs gain an Activity sensor. The parser accepts `eightWiredZone` expanders. Missing devices can recover on a later refresh.
- **Polling and login.** A normal refresh uses five logical reads, or six if separate AC data is needed. Late refresh results are discarded. The integration uses `hikaxpro==3.0.0b1` and distinguishes login refusals, account locks, permission errors and connection problems. Follow the reauthentication prompt for the affected entry. Wait for a locked account to unlock before retrying.
- **Siren compatibility.** An unsupported response marks only the affected siren control unavailable. Permission and transport errors remain separate.

## Beta limitations

- Live listening defaults to off. Use the local HTTP connection only on a trusted network. Home Assistant history may store event times, zone and area numbers and arming activity. Keep logs, registry files and credentials private.
- A live event is a report received by Home Assistant. **Polling still supplies the current alarm state.** Messages during disconnects can be lost. There is no replay. A restored timestamp can refer to an earlier event. Use [one event source per notification](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/docs/LIVE_EVENTS.md#zone-notification) to avoid duplicates.
- The stream combines zone alarm and tamper reports. An unmatched zone appears on the panel only. Exact repeats within 250 ms on one connection can be suppressed. [Area summaries](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/docs/LIVE_EVENTS.md#area-summary) can merge or split actions. General PIR motion while disarmed remains unverified.
- Offline testing covers Home Assistant **2025.12.5** and **2026.2.3**. Firmware **1.2.9 build 240621** is the reference version. Compatibility with every panel and newer firmware is unconfirmed. [Firmware 1.3.1](https://github.com/petrleocompel/hikaxpro_hacs/blob/v4.0.0-beta.2/README.md#firmware) has mixed community reports, including a [login failure](https://github.com/petrleocompel/hikaxpro_hacs/issues/222).

For feedback, include the old and new integration versions, HA version, panel model, firmware and a redacted description of the affected entities or automation. [Changes since v4.0.0-beta.1](https://github.com/petrleocompel/hikaxpro_hacs/compare/v4.0.0-beta.1...v4.0.0-beta.2) · [Full comparison since v3.4.3](https://github.com/petrleocompel/hikaxpro_hacs/compare/v3.4.3...v4.0.0-beta.2)
