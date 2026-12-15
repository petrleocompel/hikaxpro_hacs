# AX Pro v4 Alpha 8 · on-demand HTTP event observation

Start from Alpha 7 (`a55a873`). The [research notes](ALERTSTREAM_RESEARCH.md)
identify a possible armed event in [issue #143](https://github.com/petrleocompel/hikaxpro_hacs/issues/143#issuecomment-2539078982).
This experiment checks which messages the two panels actually deliver.
Keep `hikaxpro==2.3.1`, existing registry keys, alarm state and polling unchanged.

## How to test

1. On the HA device page for **one** panel, open Diagnostics. Choose
   **Start event stream test**. This button is separate from all panel
   controls. No alarm, arming or reporting changes are needed.
2. Watch **Event stream test**. During `running`, leave normal polling in
   place. The sensor attributes contain counters. The final state reports
   why the observation stopped. A `time_limit` with valid parts is an
   expected result for a persistent stream.
3. Download diagnostics for this config entry before another test or
   reload. Look under `data.event_stream` for `status` and `counts`.
   Inspect `poll_statistics` for any new failures. The integration keeps
   the latest sample in memory. HA may record the sensor and its anonymous
   attributes in history.
4. Only after the first observation finishes, try the other panel. Allow
   five minutes between starts on the same entry, including after reload.
   If a session is rejected or ordinary polling suffers, stop testing
   and check normal operation. The integration never retries this read.

### Interpreting a result

| Status | Meaning |
| --- | --- |
| `idle` | No test started since entry setup. |
| `running` | One manual observation is in progress. |
| `complete` | The panel ended the stream. |
| `time_limit`, `size_limit`, `part_limit` | The observation reached its time, byte or message limit. Counts cover only the observed portion. |
| `timeout`, `connection_error` | Connection, read or transport problem. |
| `auth_required`, `http_error` | Session unavailable or rejected, or the HTTP request failed. |
| `unsupported`, `invalid` | The response could not be interpreted safely. |

The sensor shows the outcome of the diagnostic request. No alarms,
automations or zone state changes are inferred from the counts. Quiet
samples, incomplete frames and heartbeats alone cannot confirm or exclude
support for particular events.

The first delimiter selects the multipart framing. For a header containing
`boundary=--boundary`, the parser accepts the standard `----boundary` and
the compatibility form `--boundary`. It keeps that choice for the whole
response. Both forms have synthetic coverage. The actual framing on each
panel still needs field validation. EOF without a complete part or a closing
delimiter yields `invalid`.

### Message counters

| Counter | One complete message counted |
| --- | --- |
| `heartbeat_videoloss_inactive` | Documented HTTP stream heartbeat pair |
| `heartbeat_active` | Pair matching the ISAPI subscription heartbeat example |
| `cid_zone_alarm_tamper` | Active CID envelope with nested `zoneAlarmTamper` |
| `cid_arm_and_disarm` | Active CID envelope with the shared `armAndDisarm` type |
| `cid_active_other` | Active CID with an unknown or missing nested type |
| `cid_inactive` | Inactive CID envelope, which alone cannot identify a reset |
| `other_messages` | Other parsed alert envelopes, including general ISAPI event types |

These counts describe deliveries. A panel may repeat a single event several
times. Binary attachments, incomplete messages and unparseable parts do not
contribute to these counters. A quiet connection may hit the 30-second
idle timeout before the overall two-minute limit. The connection and
initial response have a 10-second deadline. As with the pinned client,
the request uses plain HTTP on the configured panel network.

## Scope

1. A diagnostic button on each panel starts one short observation only
   when explicitly pressed. Show progress and a sanitized summary on a
   diagnostic sensor and in the entry download. No automatic start,
   periodic connection, extra status refresh or alarm command.
2. Allow one concurrent observation across entries. Stop after 120 seconds,
   8 MiB, 256 complete parts or cancellation. Enforce a five-minute minimum
   between starts on the same entry. Close any active response on unload.
3. Reuse the current client's session cookie and user level for one isolated
   asynchronous HTTP GET to the configured host and the exact path
   `/ISAPI/Event/notification/alertStream`. No query string, redirects,
   proxies, automatic login, retries or changes to the polling client.
   Use bounded connection and read timeouts. Close on all exits.
4. Parse bounded multipart JSON and XML incrementally. Distinguish the two
   documented heartbeat pairs, active `cidEvent` with nested `zoneAlarmTamper`,
   active `armAndDisarm`, inactive CID envelopes and other messages.
   Withhold unknown tokens, IDs, times, names, credentials, addresses,
   message text and raw frames. Count complete messages only. Repeated
   messages need not represent separate alarms. Never infer arm direction,
   reset or disarmed motion.
5. Exercise framing, privacy, timeouts, failure, cancellation, isolation and
   real HA entity setup offline. Review with Sol 6.1 through Grok Build.
   Deploy the tested commit on the local HA instance. No listener should
   start during deployment. Verify both panels still update normally.

Continuous listening and event publication remain gated on field evidence.
Use ordinary activity only and leave reporting settings unchanged.
