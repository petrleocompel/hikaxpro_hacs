# hikaxpro_hacs
HACS repository of Hikvision Ax Pro integration for home assistant

> [!WARNING]
> **v4.0.0-beta.1 is a pre-release with breaking changes.** Read the
> [release notes and upgrade checklist](docs/RELEASE_4.0.0-beta.1.md) before installing.
> Back up Home Assistant and keep your existing entries. Check the reversed
> [Zone Armed states](#zone-armed-diagnostic), explicit multi-panel service
> targets and handling of unavailable values. A code-only downgrade cannot
> undo the registry migration. See the [migration guide](docs/V4.md) and
> [optional offline check](docs/V4.md#check-copied-registries).

This beta uses `hikaxpro==3.0.0b1`. Follow the Home Assistant
[reauthentication prompt](docs/ALPHA_14.md) if the panel rejects your
credentials. Wait for a locked account to unlock before signing in again.

**Type**: Local integration (not using any cloud connection - only connecting to device)
**IOT Class**: `local_polling` aka Pulling data from device in predefined interval (default 30 sec)

For reporting issue with log please use issues.
For feature request there is a feature request in issues.
For other questions checkout first [#FAQ](#faq) section. Otherwise, use [discussions](https://github.com/petrleocompel/hikaxpro_hacs/discussions).

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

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
you need. See the [v4 guide](docs/V4.md#what-changes-in-400-alpha3) for
the diagnostic comparison of status sources.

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
⚠️ Last working stable FW - `1.2.9 Build: 240621`.
Warning for now. Newer firmware was reported that causes instabilities. 


### HACS

1. Install HACS if you don't have it already
2. Open HACS in Home Assistant
3. Go to "Integrations" section
4. Click ... button on top right and in menu select "Custom repositories"
5. Add repository https://github.com/petrleocompel/hikaxpro_hacs and select category "Integration"
6. Search for "hikaxpro_hacs". To test v4, enable pre-releases and select `v4.0.0-beta.1` before installing.
7. Restart Home Assistant

### Manual

Download and extract the [v4 beta archive](https://github.com/petrleocompel/hikaxpro_hacs/archive/refs/tags/v4.0.0-beta.1.zip).
Copy only the `custom_components/hikvision_axpro` directory into your Home
Assistant configuration's `custom_components` folder, replacing the previous
`hikvision_axpro` directory if present. Restart Home Assistant.

## Diagnostics in v4

On the panel device, check LAN, Wi-Fi, mobile network and cloud connectivity,
LAN IP conflict, signal levels (0–4) and failed refreshes. The panel reports
its own connections. Home Assistant continues to use the local API. Enable
**Refresh duration** to record cycle times in milliseconds. It is disabled
by default to limit history writes. See [Alpha 7 diagnostics](docs/ALPHA_7.md#alpha-7-diagnostics).

Use the diagnostics download for one AX Pro entry to inspect refresh health,
device counts, AC data sources and average refresh times without contacting
the panel. Statistics reset when the entry reloads. Keep full logs private.
The integration skips the standalone AC request when the current host reading is
valid. See [the v4 guide](docs/V4.md#what-changes-in-400-alpha6) for the
five- and six-read paths, error categories and matched changes.

### Optional live events

In **Settings → Devices & services → Hikvision AX Pro**, configure the
selected panel and enable **Listen for live events instead of manual tests**.
This setting defaults to off. The **Panel events** entity reports active
`zone_alarm_tamper` and `arm_and_disarm` messages. **Event stream connection**
shows connection status and counters. Regular polling continues to supply
the alarm state. Events can be missed while disconnected. Use this experimental
feature on a trusted local network as it uses the panel's HTTP session.
See [live events](docs/ALPHA_10.md) for limitations and recovery.

When available, the event also includes the matching `zone_id` and
`area_id`, or the arming `direction` (`arm` or `disarm`) and `arming_mode`.
Use the [event attributes guide](docs/ALPHA_11.md) for examples, unknown
values and the privacy implications of HA history.

A short report can fall between status reads. **Last zone alarm or tamper**
on the panel and **Alarm or tamper** on the matching zone keep its receipt
time even after disarming. Choose one of these entities for an automation.
See [zone event history and an example notification](docs/ALPHA_12.md).

For one notification per group of area reports, use **Arming and disarming
summary** on the panel. It groups matching reports until a 1.5-second pause
or a 10-second limit. Timing can merge or split actions. See the [grouping
rules and local notification example](docs/ALPHA_13.md).

### Optional event stream test

With live events off, the manual tests remain available.
In the panel's Diagnostics section, choose **Start event stream test**
(two minutes) or **Listen for events for 15 minutes**. Only one manual
test can run at a time. **Stop event stream test** closes the local connection
and keeps the results. Watch **Event stream test** and download the entry
diagnostics before reloading or starting another test. Manual tests require an
explicit start. See [the field test guide](docs/ALPHA_9.md).

## FAQ

### Can I see sensors with this?
Yes, supported sensors are [listed above](#supported-sensors--detectors).
> ⚠️ But there is a delay of pulling interval to see the data / the status. 

### Can I make data appear faster? / Can I speed up updating sensors?
The default polling interval is **30 seconds**. Shorter intervals can overload
the panel, especially with cameras or many devices. For short alarm reports,
try [optional live events](#optional-live-events) first.

Related reports

- [Real time update and sensor excluding #157](https://github.com/petrleocompel/hikaxpro_hacs/issues/157)
- [Hikvision IP Cam disconnected by AX Pro #124](https://github.com/petrleocompel/hikaxpro_hacs/issues/124)

### Can live events replace polling?

Keep polling enabled. The [HTTP event stream](docs/ALPHA_10.md) can deliver
short events between refreshes. It does not provide a complete inventory,
current alarm state or confirmed updates for all motion sensors.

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
