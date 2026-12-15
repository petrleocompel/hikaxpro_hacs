# AX Pro v4 Alpha 9 · observing an event on one panel

Both Alpha 8 samples lasted 120 seconds and contained 54 inactive CID
messages each. No active CID arrived even though HA observed activity
on two wired zones on the M2H. The rate is consistent with periodic traffic.
The meaning of the inactive messages still needs verification.

## Manual test

1. Open **Diagnostics** on the selected panel's device page. Press
   **Listen for events for 15 minutes**. The original **Start event stream
   test** is still a two-minute observation.
2. Check **Event stream test**. Its state should be **Listening**. A rising
   `cid_inactive` count confirms that HA is receiving and parsing messages.
   The first message in each category updates the sensor immediately.
   Further counts appear on normal HA refreshes and when the test ends.
3. For an event that occurs during the test, allow at least one regular
   polling interval afterwards for comparison. **Stop event stream test**
   closes the local connection and keeps the partial result. Stopping an
   idle entry has no effect on a different entry.
4. Download the diagnostics for that entry before starting another test
   or reloading HA. Inspect `data.event_stream` and `data.poll_statistics`.
   No raw capture is needed.

Both tests require a manual start. They share the original one-connection
limit across panels and a five-minute minimum between starts per entry.
Each makes one HTTP GET using the existing session. No retries, extra
status reads, panel settings or control commands are involved. A session
rejection ends the test. The 8 MiB data cap, 10-second connection deadline
and 30-second idle timeout still apply. The extended mode allows 1024
complete parts, compared with 256 for the shorter mode. At the observed
rate, 15 minutes would produce roughly 405 messages.

## Reading the result

- `status` includes the [Alpha 8 outcomes](ALPHA_8.md#interpreting-a-result)
  and `stopped` for a manual stop. `elapsed_ms` and `limit_seconds` distinguish
  the actual observation window from the requested maximum.
- `counts` retains the [seven message categories](ALPHA_8.md#message-counters).
  `cid_zone_alarm_tamper` is the strongest candidate for the active envelope
  seen in [issue #143](https://github.com/petrleocompel/hikaxpro_hacs/issues/143#issuecomment-2539078982).
  Multiple deliveries may represent one occurrence. A zero count cannot
  rule out a panel alarm.
- `cid_fields.active` and `cid_fields.inactive` count the presence of an
  uppercase or lowercase CID container and known nested fields. A message
  may contribute to several counters. `no_container` distinguishes bare
  envelopes from a container without a type (`no_type`). Ambiguous containers
  are counted separately. The specific flags `zone_alarm_tamper`,
  `arm_and_disarm` and `code_1103` track known tokens even on an inactive
  envelope. Counts across fields do not establish that they occurred together.
- `sample_1103` tracks the narrower [issue #143 example](https://github.com/petrleocompel/hikaxpro_hacs/issues/143#issuecomment-2539078982).
  It requires the nested type `zoneAlarmTamper`, code 1103 and both zone
  and system fields on one message. It separates active and inactive
  envelopes without storing the zone or system values.
- `message_timing` reports the number of deliveries and first and last
  offsets in milliseconds from the manual start. Repeated deliveries add
  minimum, mean and maximum gaps. A zero gap can mean messages shared one
  network read. These are local receipt times. They cannot measure network
  latency or panel clock accuracy.
- `pir_messages` isolates the subset of `other_messages` with an explicit
  top-level event type `PIR`. This alone cannot establish zone activity.
- `poll_samples` counts successful and failed coordinator updates during
  observation. The `signals` section counts samples with at least one
  `zone_trigger`, `zone_alarm` or `area_alarm` indication. A persistent
  indication can count on multiple polls. Compare the first offsets
  with stream arrivals. The first regular poll can miss a short event or
  already include a condition present before the observation started.

Only observed categories appear in the detailed counters. No device IDs,
zone numbers, absolute timestamps, event text, raw codes or credentials
are included. The integration keeps this report in memory per entry. HA
can retain sensor history. This experiment never sets the alarm state
from an event or publishes an alarm automation trigger.

## Related polling and voltage checks

The Security Control SDK Developer Guide V6.1.5.X, `JSON_BatteryList`
(GUID-598C880E-B7FE-4BFF-BADE-DE512483D503), specifies integer volts.
Keep the existing unit. Both battery sources agreed on two voltage
changes during the M2H observation period. The source of the temporary
drop is undetermined. Do not mask readings or infer battery health from
that observation alone.

The Alpha 8 mean zone read times were 15.5 and 18.9 ms. A fast individual
request cannot establish a safe sustained request rate. Keep regular
polling unchanged during the event test so the new HTTP connection is
the only change in traffic. Compare the paired results before trying
a faster zone-only schedule.
