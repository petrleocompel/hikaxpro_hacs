# Live events in Home Assistant

A short alarm can start and end between two refreshes. The panel's local
HTTP stream can deliver that report immediately. **Use polling for the
current alarm state.** There is no replay for messages missed while
disconnected. Use the stream on a trusted local network.

## Enable listening

1. Open **Settings → Devices & services → Hikvision AX Pro** and choose
   **Configure** for the panel.
2. Enable **Listen for live events instead of manual tests** and save.
   The entry reloads. Listening is off by default and independent per panel.
3. On the panel device, check **Event stream connection**. **Listening**
   means the panel accepted the connection with multipart headers. The
   first matching report can arrive later.

Choose **one source per notification**. The same report can update more
than one entity.

| Event entity | When it updates |
| --- | --- |
| **Panel events** | Every accepted alarm/tamper or arming/disarming report |
| **Last zone alarm or tamper** on the panel | Every alarm/tamper report, including an unresolved zone |
| **Alarm or tamper** on a zone | Only reports matched to that zone |
| **Arming and disarming summary** on the panel | One [summary](#area-summary) per group of area reports |

## Event attributes

An event entity shows the time Home Assistant received or published the
event. It can start as **Unknown** or restore an earlier time after restart.
Disarming leaves the last alarm report visible. Each new delivery replaces
the previous attributes and increments a local `sequence` since entity setup.

**Panel events** uses `event_type` values `zone_alarm_tamper` and
`arm_and_disarm`. The two alarm-only entities use `zone_alarm_tamper`.
This combined category cannot distinguish alarm from tamper.

| Attribute | Present when | Value |
| --- | --- | --- |
| `zone_id` | `zone_alarm_tamper` and one matching zone in this panel's current inventory | Numeric AX Pro zone ID, including zero |
| `area_id` | Either category and a known area on this panel | Numeric partition ID |
| `direction` | `arm_and_disarm` with a recognized, unambiguous code | `arm` or `disarm` |
| `arming_mode` | The code also specifies a mode or automatic operation | `away`, `stay` or `automatic` |

IDs must match the same panel's inventory exactly. A failed refresh
withholds inventory-derived IDs. Missing fields are unknown. Home Assistant
history can retain the numeric IDs and action. Raw CID messages, names and
codes stay out of the event attributes.

## Zone notification

Replace `event.example_last_zone_alarm` with the panel's **Last zone alarm
or tamper** entity, or use one zone's **Alarm or tamper** entity. Paste the
example into the YAML editor for a single automation. It creates a local
Home Assistant notification.

```yaml
alias: AX Pro zone report
triggers:
  - trigger: state
    entity_id: event.example_last_zone_alarm
conditions:
  - condition: template
    value_template: >-
      {{ trigger.from_state is not none
         and trigger.from_state.state != 'unavailable'
         and trigger.to_state is not none
         and trigger.to_state.state not in ['unknown', 'unavailable']
         and trigger.to_state.attributes.get('event_type') == 'zone_alarm_tamper'
         and (trigger.from_state.state != trigger.to_state.state
              or trigger.from_state.attributes.get('sequence')
                 != trigger.to_state.attributes.get('sequence')) }}
actions:
  - action: persistent_notification.create
    data:
      title: AX Pro
      message: >-
        Alarm or tamper reported for zone
        {{ trigger.to_state.attributes.get('zone_id', 'unknown') }},
        area {{ trigger.to_state.attributes.get('area_id', 'unknown') }}.
mode: queued
```

Both examples read `trigger.to_state` so a later report cannot replace
the triggering details. They ignore restored states on entity creation
and transitions from `unavailable`. They accept the first delivery from
`unknown` and check `sequence` for two reports in the same millisecond.

## Area summary

One action can generate a report for each area. **Arming and disarming
summary** groups reports with the same direction and mode on one panel
and connection. Individual **Panel events** and zone reports remain immediate.

| Attribute | Example | Meaning |
| --- | --- | --- |
| `event_type` | `arm` | Direction reported by the panel, either `arm` or `disarm` |
| `area_ids` | `[0, 3]` | Sorted IDs of the areas observed in this group |
| `area_count` | `2` | Number of distinct reported areas |
| `arming_mode` | `away` | Optional mode, one of `away`, `stay` or `automatic` |
| `sequence` | `1` | Local group number since entity setup |

The group closes after 1.5 seconds of silence, 10 seconds total or 256
areas. A repeated area, direction change or mode change starts a new group.
An unresolved area or direction closes the group and remains visible only
in **Panel events**. Reconnects separate groups. Unloading the entry drops
any pending group. Timing can merge separate actions or split a single action.

Replace `event.example_arming_summary` with your panel's summary entity.

```yaml
alias: AX Pro area summary
triggers:
  - trigger: state
    entity_id: event.example_arming_summary
conditions:
  - condition: template
    value_template: >-
      {{ trigger.from_state is not none
         and trigger.from_state.state != 'unavailable'
         and trigger.to_state is not none
         and trigger.to_state.state not in ['unknown', 'unavailable']
         and trigger.to_state.attributes.get('event_type') in ['arm', 'disarm']
         and (trigger.from_state.state != trigger.to_state.state
              or trigger.from_state.attributes.get('sequence')
                 != trigger.to_state.attributes.get('sequence')) }}
actions:
  - action: persistent_notification.create
    data:
      title: AX Pro
      message: >-
        {% set report = trigger.to_state.attributes %}
        {{ 'Arming' if report.event_type == 'arm' else 'Disarming' }}
        reported for {{ report.area_count }} area{{ 's' if report.area_count != 1 else '' }}
        ({{ report.area_ids | join(', ') }}).
mode: queued
```

## Duplicate reports

Within one connection, the listener suppresses identical message bodies
in the same category within 250 ms of the first accepted copy. Changes in
formatting or metadata can still produce two events. Identical legitimate
repeats can be merged. The filter resets on reconnect.

## Connection diagnostics

The **Event stream connection** sensor and the `live_stream` section in
the diagnostics download share the same counters. Each panel keeps its
own totals in memory.

| Attribute | Meaning |
| --- | --- |
| `connections` | HTTP responses with accepted multipart headers, including the first one |
| `reconnects` | Accepted connections after the first |
| `failures` | Failed attempts and connections ending early or without usable messages |
| `events` | Accepted messages after duplicate filtering |
| `duplicates` | Messages suppressed by the 250 ms filter |
| `last_event` | Most recently accepted category |
| `last_outcome` | Result of the previous connection attempt, including while a new one is open |

Each accepted message counts once even if it updates several entities.
The download also includes `live_stream.detail_counts` with `zone_matched`,
`zone_unresolved`, `arm`, `disarm` and `direction_unknown` after filtering.
Counters reset on entry reload or Home Assistant restart.

### Connection recovery

A healthy connection that ends after at least one minute of traffic can
reopen after two seconds. Repeated short connections and transport failures
use increasing delays of 15, 30, 60, 120, 240 and then 300 seconds. Failed
polling defers another attempt. The connection uses the existing HTTP
session with no independent login. A rejected session or an unsupported
response stops automatic retries. Check normal connectivity and reload
the entry to resume after resolving the cause.

The existing limits apply to each connection. A single response is bounded
to 15 minutes, 8 MiB and 1024 parts with a 10-second connect timeout and
30-second idle timeout. No event is guaranteed during a reconnect gap.

## Manual test

With continuous listening off, open **Diagnostics** on the panel device.
Choose **Start event stream test** (up to two minutes or 256 parts) or
**Listen for events for 15 minutes** (up to 1024 parts). Watch **Event
stream test**. Use **Stop event stream test** to finish early and keep
the results. Tests count messages without publishing events or changing
the polling interval.

Only one manual test can run across all panels. Wait at least five minutes
between starts on the same entry. Each test opens one connection with no
automatic retry. Download the [entry diagnostics](DIAGNOSTICS.md#diagnostic-download)
before reloading or starting another test. In `event_stream` look for

- `status`, `elapsed_ms` and `limit_seconds` to check how long the test ran.
- `counts` for active `cid_zone_alarm_tamper` and `cid_arm_and_disarm`
  messages. Heartbeats and `cid_inactive` alone cannot confirm an alarm.
  A zero count cannot rule one out.
- `cid_fields` for field presence and `sample_1103` for a zone alarm/tamper
  message containing code 1103, zone and system together.
- `message_timing` for local arrival offsets and gaps. Compare `poll_samples`
  to see whether regular refreshes also observed a signal.
- `pir_messages` for explicit PIR messages. Motion reporting while disarmed
  remains unverified. See the [stream findings](DEVELOPMENT.md#event-stream).
