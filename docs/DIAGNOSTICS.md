# AX Pro diagnostics

Start with the panel device in **Settings → Devices & services → Hikvision
AX Pro**. For several panels, check the affected entry separately. Download
its diagnostics before a reload or restart clears the in-memory counters.

## Login and recovery

Setup signs in before reading the panel identity. A successful response
continues with the same device, zone, output and capability discovery.
The client handles session renewal. The integration does not repeat the
login when renewal fails within a refresh.

| Reported condition | What to expect |
| --- | --- |
| Wrong credentials | HA prompts for new credentials for the affected entry. |
| Account temporarily locked | Wait for the account to unlock before submitting the form. Opening the form makes no login request. |
| Timeout or transport failure | Setup retries later. A failed required refresh marks the entry unavailable until recovery. |
| Expired session after renewal | The current read fails. No extra sign-in loop runs in HA. |
| Permission denied or required operation unsupported | Check the account role or firmware support. A rejected optional status read affects only that section. |
| Malformed data | Required setup reads can retry. A failed required refresh cannot overwrite the previous snapshot. |

The reauthentication form changes only the username and password. It reloads
the original entry after successful validation. Another panel with the same
display name keeps its own credentials, services and event listener.

A permission or support error on a required operation stops setup. An
authentication refusal interrupts the whole refresh even during an optional
read. Wait for the next successful refresh before relying on the readings.

## Panel and zone readings

- **Host status** summarizes the panel's own report. A positive fault
  count or active tamper overrides a healthy label. Without an explicit
  status, zero faults and a clear tamper flag together support `ok`.
  Check the panel for the cause of a fault. A fault count alone cannot
  identify it.
- **Unavailable** means the current reading is missing, invalid or affected
  by a failed refresh. Zero and `false` are valid readings. Many sensors can
  appear on a later refresh and recover without a reload. See the
  [Zone Armed change](V4.md#breaking-changes-in-automations) before upgrading.
- **Remote low battery** uses `normal` (off) and `lowPower` (on). A remote
  can report battery health without supplying a percentage.
- **Activity** on a local wired M2H zone requires `localTransmitter` and
  detector type `other`. `trigger` means on and `online` means off. Other
  statuses leave it unavailable. The input may be a contact or another
  sensor. Its activity alone cannot identify motion or an alarm.

## Communication sensors

| Reading | HA interpretation |
| --- | --- |
| LAN, Wi-Fi, mobile network, cloud | Connectivity from the corresponding `normal` or `break` reading. Each link is independent. |
| LAN IP conflict | Problem on for `ipConflict`, off for `normal` or `break`. LAN connectivity is unknown during a conflict. |
| Wi-Fi and mobile signal | Levels 0 through 4. Mobile also accepts a single decimal string in that range as documented. A level alone says nothing about connectivity. |
| Failed refreshes | Count of failed coordinator refreshes since entry setup. Stays readable during consecutive failures. Optional endpoint errors remain separate in the download. |
| Refresh duration | Milliseconds for the whole successful cycle. Disabled by default to limit recorder writes. |

Link and signal entities appear on the first recognized reading. Absent,
malformed or stale data makes them unavailable until a valid refresh.
An unused cellular link may legitimately report disconnected while HA
reads the panel successfully over LAN. No connectivity reading changes
the alarm state or masks the panel's own fault count. The integration
does not contact the cloud. It omits network names, SIM information,
traffic and provider details from entities and downloads.

## Diagnostic download

Open the entry menu and select **Download diagnostics**. The integration
reads the coordinator's memory without requesting new data from the panel.
Keep full downloads and logs private. Share only relevant, redacted fields.

1. Check `schema_version` and `coordinator_present`. Without a coordinator
   these are the only fields the integration supplies.
2. Check `last_update_success` and `poll_statistics`. If the last refresh
   failed, the report omits the previous snapshot's readings and timings.
3. After a successful refresh, inspect `counts` for inventory totals and
   `refresh` for `duration_ms`, `logical_reads` and per-section `read_ms`.
   The report also includes `ac_sources` and `poll_comparison`.
4. For continuous listening see [live_stream](LIVE_EVENTS.md#connection-diagnostics).
   For a manual observation see [event_stream](LIVE_EVENTS.md#manual-test).

## Polling and power

A normal refresh reads areas, zones, peripherals, host status and hub
batteries. A current boolean `HostStatus.ACConnect` supplies mains power,
including `false` for disconnected. The standalone AC read is then
`skipped`. A missing, invalid or failed host reading adds a sixth read
for AC. Login, session renewal and initial discovery are outside this count.

`ac_sources` classifies each source as `valid`, `missing`, `invalid` or
`request_failed`, with `skipped` for the unused direct read. These labels
describe data quality. Use the AC power entity for the actual power state.

In `poll_statistics`, `successes` and `failures` count refreshes.
`avg_duration_ms` uses successful cycles. Each `avg_read_ms` average covers
only calls made in those cycles. `failed_reads` identifies the section that
stopped a cycle. `optional_errors` counts failed sections on otherwise
successful cycles. The categories are `timeout`, `transport`, `http`,
`response` and `other`.

## Comparing sources

Home Assistant continues to read batteries and peripherals directly.
`poll_comparison` compares them with the same refresh's host response.
The labels are `match`, `different`, `both_empty` and `unavailable`.
Order and JSON types matter. Invalid or duplicate IDs prevent comparison.
Power comparison also allows `skipped`. The top-level fields describe
the last successful refresh. Totals appear under `poll_statistics`.

- `battery_differences` counts `percent`, `voltage`, `status`, `inventory`,
  `order` and `other` once per affected category per differing refresh.
  Several categories can change together.
- `battery_match_after_difference` counts a difference immediately followed
  by a match. A failed refresh or unavailable comparison breaks the pair.
- `matched_changes` counts consecutive matching snapshots where a valid
  reading changed for the same device. `matched_change_fields` names the
  readings, such as battery voltage or a remote's `charge`. A field counts
  once per pair even when several devices change.

For example, two sources can agree at 80% and then agree at 79%. That
adds a matched change and zero differences. Agreement alone cannot tell
which source updated first or whether either missed a brief transition.
