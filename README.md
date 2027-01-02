# Hikvision Ax Pro
Hikvision Ax Pro integration for Home Assistant

> [!WARNING]
> **v4.0.0-beta.2 is a pre-release with breaking changes.** Read the
> [release notes and upgrade checklist](docs/RELEASE_4.0.0-beta.2.md) before installing.
> Back up Home Assistant and keep your existing entries. Check the reversed
> [Zone Armed states](#zone-armed-diagnostic), explicit multi-panel service
> targets and handling of unavailable values. A code-only downgrade cannot
> undo the registry migration. See the [migration guide](docs/V4.md) and
> [optional offline check](docs/V4.md#check-copied-registries).
>
> To install it, follow [Beta versions](#beta-versions).

This beta uses `hikaxpro==3.0.0b1`. Follow the Home Assistant
[reauthentication prompt](docs/DIAGNOSTICS.md#login-and-recovery) if the panel rejects your
credentials. Wait for a locked account to unlock before signing in again.

Home Assistant connects directly to the panel on your local network. It polls
for current states every 30 seconds by default (`local_polling`). In v4 you can
also [listen to the panel's live event stream](#optional-live-events) to catch
short alarm reports between polls.

For reporting issue with log please use issues.
For feature request there is a feature request in issues.
For other questions checkout first [#FAQ](#faq) section. Otherwise, use [discussions](https://github.com/petrleocompel/hikaxpro_hacs/discussions).

<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=petrleocompel&repository=hikaxpro_hacs&category=integration)
<!-- ha-marketplace:exclude-end -->

## Supported devices
- AX Pro series
- AX Hub - introduced in version 1.2.0 

## Support
- Sub zones control (Opt-in - after configuration reload integration)

### Supported Sensors / Detectors
- Wireless external magnetic sensors
- Wireless slim magnetic sensor
- Wireless magnet Shock Detector
- Wireless temperature humidity sensors
- Wireless PIR sensors
- Wireless glass break sensors
- Wireless PIR AM curtain sensor
- Wireless PIR CAM sensor
- Wired magnetic contact sensor
- Wireless Smoke Detector

### Zone Armed diagnostic

In v4 and the 3.5.0 development build, **Zone Armed** follows Home Assistant's
lock device class. An armed zone reads **Locked** (`off`). A disarmed zone
reads **Unlocked** (`on`). If the zone or its armed flag disappears during
a refresh, the sensor becomes unavailable until valid data returns.

**Before upgrading**, reverse any raw `on` and `off` checks for this specific
diagnostic in triggers, conditions and templates. Use an explicit state
check so that `unavailable` cannot be mistaken for either state. The alarm
control panel, zone alarm and stay-away sensors keep their existing meanings.

### Missing readings in v4

Zone sensors and peripheral diagnostics can appear after startup on a
successful refresh. A missing measurement or an unknown relay state can
make the entity unavailable. In automations, check for the specific state
you need. See how to [compare status sources](docs/DIAGNOSTICS.md#comparing-sources).

### Local wired activity in v4

On M2H, look for **Activity** on a local wired zone reported as `other`
with `localTransmitter`. It reads **on** for `trigger`, **off** for
`online` and **unavailable** for other states. It describes the input
without assuming a particular detector type. Brief activity between polls
can be missed.

### Remote batteries

Each detected key fob gets a low-battery diagnostic from the regular
peripheral status response. `lowPower` turns it on and `normal` turns it off.
An absent or unrecognized reading makes it unavailable. Key fobs first
seen after setup are added on the next successful refresh. This check
adds no polling requests and does not estimate a battery percentage.

### Attributes
- Alarm
- Armed
- Battery
- Bypass
- Humidity
- Is via repeater
- Magnet presence
- Signal
- Stay away
- Status
- Tamper
- Temperature

### Examples
Example screens of integration. 

**Magnetic Sensor**
![Magnetic Sensor](https://user-images.githubusercontent.com/9423543/222737996-4eefb9a5-a09a-4713-a87e-71664580aaf2.png)

**PIR Sensor**
![PIR Sensor](https://user-images.githubusercontent.com/9423543/222738007-1961348c-9e94-46de-9a29-40aedc726e38.png)

**Main System Device**
![Main System Device](https://user-images.githubusercontent.com/9423543/224548626-823a6cfa-5c15-4a6a-97d2-32831797253c.png)


## Installation

### Pre-check
> ⚠️ Please make sure your user you will be using will have role "Admin" and it is not same as "Installer" or remove the "Installer" completely. (Referring to issue #108)


#### Firmware

**1.2.9 build 240621** remains the reference firmware for this integration.

**1.3.1** has mixed community reports. In [discussion #204](https://github.com/petrleocompel/hikaxpro_hacs/discussions/204),
one AX Pro owner reported several weeks of stable use and mentioned a
[full panel reset after upgrading from 1.3.0](https://github.com/petrleocompel/hikaxpro_hacs/discussions/204#discussioncomment-17892210).
Another owner reported a [login failure with `hikaxpro` 2.3.1](https://github.com/petrleocompel/hikaxpro_hacs/issues/222).
Neither report confirms whether the v4 live event stream works on 1.3.1.

<!-- ha-marketplace:exclude-start -->
### Via quick link button
[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=petrleocompel&repository=hikaxpro_hacs&category=integration)

### Manually via Marketplace
1. Open **Settings → Marketplace** in Home Assistant 2026.11 or newer.
2. Until this repository is listed in the Marketplace catalog, add it from a link or with **Add from link**. This requires a Home Assistant administrator and a GitHub account connected to the Marketplace.
   - URL: https://github.com/petrleocompel/hikaxpro_hacs
   - Category: **Integration**
3. Open the **Hikvision Ax Pro** repository page.
4. Install the integration. For a pre-release, follow [Beta versions](#beta-versions).
5. Restart Home Assistant.

### Via HACS (Home Assistant 2026.10 and older)
1. Add this repository as a custom repository in HACS with category **Integration**.
2. Open **Hikvision Ax Pro** and select **Download**. For a pre-release, follow [Beta versions](#beta-versions).
3. Confirm the download.
4. Restart Home Assistant.

### Manual

Download and extract the source code archive of the version you want from the
[releases page](https://github.com/petrleocompel/hikaxpro_hacs/releases).
Copy only the `custom_components/hikvision_axpro` directory into your Home
Assistant configuration's `custom_components` folder, replacing the previous
`hikvision_axpro` directory if present. Restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

### Beta versions

Beta and other pre-release versions are for testing and can include breaking
changes. Before installing one, read its notes on the
[releases page](https://github.com/petrleocompel/hikaxpro_hacs/releases) and
back up Home Assistant. Installing an older version may not undo changes made
by a beta, so keep the backup in case you need to go back.

**Marketplace (Home Assistant 2026.11 or newer)**

1. Open the **Hikvision Ax Pro** page in **Settings → Marketplace**.
2. Open the three-dot menu and choose **Install another version**.
3. Select the pre-release you want and confirm the installation.
4. Restart Home Assistant if prompted.

To receive future pre-releases as updates, choose **Include pre-releases** in
the same menu. **Exclude pre-releases** turns this off. The installed beta
stays until a newer stable version is available.

**HACS (Home Assistant 2026.10 and older)**

1. Find **Hikvision Ax Pro** in HACS.
2. From its three-dot menu, choose **Download**, or **Redownload** if it is already installed.
3. Expand **Need a different version?** and select the pre-release you want.
4. Confirm the download and restart Home Assistant.

To receive future pre-releases as updates, open **Settings → Devices & services → Entities**,
show disabled entities, enable the **Pre-release** switch that HACS created for
this integration and turn it on. The switch appears after the integration is
downloaded and Home Assistant restarts.

**Manual**

On the [releases page](https://github.com/petrleocompel/hikaxpro_hacs/releases),
choose a release marked **Pre-release** and download its source code archive.
Replace `custom_components/hikvision_axpro` in your Home Assistant
configuration with the directory from the archive and restart Home Assistant.

## Diagnostics in v4

On the panel device, check LAN, Wi-Fi, mobile network and cloud connectivity,
LAN IP conflict, signal levels (0–4) and failed refreshes. The panel reports
its own connections. Home Assistant continues to use the local API. Enable
**Refresh duration** to record cycle times in milliseconds. It is disabled
by default to limit history writes. See [communication diagnostics](docs/DIAGNOSTICS.md#communication-sensors).

Use the diagnostics download for one AX Pro entry to inspect refresh health,
device counts, AC data sources and average refresh times without contacting
the panel. Statistics reset when the entry reloads. Keep full logs private.
The integration skips the standalone AC request when the current host reading is
valid. See [polling diagnostics](docs/DIAGNOSTICS.md#polling-and-power) for the
five- and six-read paths, error categories and matched changes.

## Optional live events

Home Assistant can listen continuously to the panel's local HTTP event
stream (`alertStream`). A short alarm can start and end between polls and
still trigger an automation. Listening is **off by default** for each panel.

1. Go to **Settings → Devices & services → Hikvision Ax Pro** and choose
   **Configure** for the panel you want to monitor.
2. Enable **Listen for live events instead of manual tests** and save.
3. On the panel device, check that **Event stream connection** shows
   **Listening**. Event entities can show **Unknown** until the first matching report.

| What you want to receive | Event entity |
| --- | --- |
| Individual alarm, tamper, arming and disarming reports | **Panel events** on the panel |
| The last alarm or tamper report from any zone, even if the zone is unknown | **Last zone alarm or tamper** on the panel |
| An alarm or tamper report from one specific zone | **Alarm or tamper** on that zone |
| A group of area arming or disarming reports | **Arming and disarming summary** on the panel |

For an [alarm notification](docs/LIVE_EVENTS.md#zone-notification), choose one event entity to
avoid duplicate notifications. Alarm and tamper share a single event type
(`zone_alarm_tamper`). The last report time stays visible after disarming.
When available, [event attributes](docs/LIVE_EVENTS.md#event-attributes) include `zone_id` and
`area_id`. Arming and disarming reports (`arm_and_disarm`) can also include
`direction` and `arming_mode`. [Area summaries](docs/LIVE_EVENTS.md#area-summary) group
reports by timing, so separate actions can occasionally be combined or split.

Use a trusted local network. The listener [reconnects automatically](docs/LIVE_EVENTS.md#connection-diagnostics)
after a normal disconnect. Events missed while disconnected cannot be replayed.
Polling continues to provide the current alarm state.

### Optional event stream test

With continuous listening off, you can run a short test to see which messages
the panel sends. Manual tests count messages without triggering event entities.
In the panel's Diagnostics section, choose **Start event stream test**
(two minutes) or **Listen for events for 15 minutes**. Only one manual
test can run at a time. **Stop event stream test** closes the local connection
and keeps the results. Watch **Event stream test** and download the entry
diagnostics before reloading or starting another test. Manual tests require an
explicit start. See [the manual test guide](docs/LIVE_EVENTS.md#manual-test).

## FAQ

### Can I see sensors with this?
Yes. The [supported sensors](#supported-sensors--detectors) update on each poll.
For short alarm or tamper reports, enable [live events](#optional-live-events).

### Can I make data appear faster? / Can I speed up updating sensors?
The default polling interval is **30 seconds**. Shorter intervals can overload
the panel, especially with cameras or many devices. For short alarm reports,
try [optional live events](#optional-live-events) first.

Related reports

- [Real time update and sensor excluding #157](https://github.com/petrleocompel/hikaxpro_hacs/issues/157)
- [Hikvision IP Cam disconnected by AX Pro #124](https://github.com/petrleocompel/hikaxpro_hacs/issues/124)

### Can live events replace polling?

No. Polling updates the panel state and sensor readings. The live stream
delivers selected events between polls. [PIR motion while disarmed](https://github.com/petrleocompel/hikaxpro_hacs/issues/143)
remains unverified.

### Why do not get in touch with HikVision to improve?
**Maybe they would have a problem with this integration**. I really do not want to get **DMCA** request.
Examples:
- https://www.home-assistant.io/blog/2023/10/13/removal-of-mazda-connected-services-integration/
- https://github.com/Andre0512/hOn?tab=readme-ov-file#takedown-story

### Cannot arm my system with HA.

Check your batteries for devices. Check that all zones are closed / not triggered.

If you use Hik-Connect app - you can press the **diagnosis** button on the "system overview page".
It will tell you why you cannot arm the system. 

This integration is not bypassing any "zones" so you might have to set it up via "Hik-Connect" / Web interface.

### Everything seems fine I can arm in "Hik-Connect" app but not in HA.

Is installer account in the system ? What account you are using with the integration?
Sadly to make it work we need to be an Admin user.

Some systems work with login "admin" some with the user who set it up via Hik-Connect account.
So even your "Hik-Connect" used email address might be the correct one.

But still in "Web Interface" of your device after you log in there should not be and Installer account. 
If there is and if it has a same email as your user it is the problem and needs to be removed.
