# AX Pro v4 Alpha 10 · Live events

This page describes the original Alpha 10 event attributes. Starting with
[Alpha 11](ALPHA_11.md), Home Assistant can also record a zone ID, area ID,
arming direction and mode when the panel provides enough information.

## Try it on one panel

1. Open **Settings → Devices & services → Hikvision AX Pro**. Choose
   **Configure** on the desired panel and enable **Listen for live events
   instead of manual tests**. Saving reloads this entry. The default is off
   for both new and existing entries.
2. On that panel's device page, check **Event stream connection**. A state
   of **Listening** means the HTTP multipart headers were accepted. The
   connection can be quiet. Check the `reconnects` attribute after the
   first stream ends. One Alpha 9 sample ended after about five minutes.
3. **Panel events** shows the last accepted event time and its
   `event_type`. Before the first event the value can be unknown.
   Download this entry's diagnostics for the `live_stream` section before
   reloading. The counters reset at setup.
4. To stop listening, disable the same option and save. This restores the
   [manual tests](ALPHA_9.md). A manual test never publishes live events.
   Entities from the inactive mode can appear unavailable in HA.

Each opted-in entry opens one HTTP stream using the session established
by the pinned client. Use a trusted network. Neither credentials nor raw
messages are included in diagnostics. Home Assistant can record accepted
event categories and their local receipt times in history.

## Interpreting events

| HA event type | Active CID type | Meaning |
| --- | --- | --- |
| `zone_alarm_tamper` | `zoneAlarmTamper` | The panel reported the combined zone alarm or tamper category. |
| `arm_and_disarm` | `armAndDisarm` | A message about arming or disarming. Direction is unknown. |

The entity exposes a local `sequence` counter so distinct messages in a
single millisecond can be distinguished. It resets on entity creation.
HA can restore the previous event timestamp on startup. A restored value
does not indicate a fresh delivery. The stream never changes panel state,
calls an alarm service or forces an extra status refresh. Polling remains
the source for current alarm state. Messages can be missed during outages,
reloads and reconnections. There is no replay.

One Alpha 9 test with one arm, alarm and disarm produced two active zone
messages one millisecond apart, eight arm/disarm messages and 133 inactive
messages. All ten scheduled reads succeeded without seeing an alarm.
Those totals cannot establish whether the two messages were identical.
The panel may report multiple records for one action.

Alpha 10 suppresses byte-identical bodies in the same category within
250 ms of the first accepted copy, scoped to one connection. A short-lived
keyed digest keeps the message content out of the comparison cache.
Different formatting or changed metadata can produce multiple events.
Identical legitimate messages inside the window may be merged. No zone
numbers, personal data or digests are exposed. Inactive messages and
unknown event categories never trigger the event entity.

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

## Connection recovery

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
