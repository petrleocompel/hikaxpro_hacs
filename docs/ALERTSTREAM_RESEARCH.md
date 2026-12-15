# AlertStream research spike (#143 / #2)

Alpha 8 includes a [manual diagnostic observation](ALPHA_8.md). Local polling remains the source of entity states.

## Documented endpoints

From Hikvision ISAPI (general) `isapi.pdf` §15.3:

| Endpoint | Role |
|---|---|
| `GET /ISAPI/Event/notification/alertStream` | Long-lived HTTP stream of device events |
| `/ISAPI/Event/notification/httpHosts` | Configure HTTP notification targets |
| `/ISAPI/Event/notification/subscribeEvent` | Subscribe / unsubscribe helpers |

The Security Control SDK HTML guide (V6.1.5.X) focuses on `SecurityCP` status/control APIs and does **not** usefully document AX Pro zone-motion event taxonomy for `alertStream`.

`hikaxpro` already defines `Endpoints.AlertStream` and the integration opens the stream only for a manual test.

## What we already observed on AX Pro

The [December 2024 HTTP samples](https://github.com/petrleocompel/hikaxpro_hacs/issues/143#issuecomment-2539078982)
include an important example from an armed installation.

- An active `eventType = cidEvent` envelope contains `CIDEvent.type = zoneAlarmTamper`,
  code 1103, zone and system fields. The reporter observed repeated delivery.
  This is evidence for an event notification. It cannot determine that every
  such event has the same cause or establish when a panel clears an alarm.
- The stream can emit `cidEvent` payloads for **arm / disarm**.
- Arm and disarm share the same CID event type (`armAndDisarm`). Distinguishing them needs careful state correlation.
- It is still unclear whether **disarmed zone motion** (PIR trigger for automations) is pushed on the stream, or only when the area is armed / when ARC-style notification flags are enabled.

ARC config mentions flags such as `zoneAlarmEnabled`, `operateEventEnabled`, `systemStatusEnabled` — these may gate what is uploaded, and may not equal a full local event bus for HA automations.

## Why the worker can return 404

The supplied `default~root-application_chunk.eb978459b1d446ce12f7.js`
shares code between device families. The header's `initData()` skips
`getWSEventSearchInfo()` unless **both** conditions hold.

| UI condition | Source | Evidence on A and B |
| --- | --- | --- |
| `bNetworkReceiver` | `/ISAPI/System/deviceInfo` has `deviceType` equal to `NetworkReceiver` | The original summaries omitted `deviceType`. |
| `bSptEventSearch` | `/ISAPI/SecurityCP/Configuration/capabilities?format=json` reports `isSupportAlarmInfoSearch` | The key is absent in both responses. The UI lookup returns undefined. |

The supplied [panel summaries](IMPLEMENTATION_PLAN.md#field-evidence) therefore
do not meet the second condition. Both advertise `isSptLogSearch` separately.
That flag does not enable this branch. The client treats the conditions as device
properties. No user setting for enabling the worker appears in this code path.

The worker URL is relative to the document. A reported 404 for a manually
requested URL is consistent with a shared client referencing an unused asset.
It does not establish why the server returned 404 or whether HTTP event streaming
works. No panel changes are needed to investigate the HTTP stream.

### Receiver-specific WebSocket code

| Client symbol | Behavior visible in the bundle |
| --- | --- |
| `getWSEventSearchInfo` | Creates `Common/static/worker/infoWorker.js` with status and data callbacks. |
| `openEventSearchWs` | Chooses WS or WSS and the corresponding device port. Uses `/ISAPI/Event/notification/alertStream` without a format query and passes `supportChannels: []` to the worker. |
| `onStatus` | Schedules a reopen after 30 seconds for `needReopen`. |
| `onData` | Parses JSON, reads `CIDEvent` and its `upload` time, then updates a new-event indicator. |

The UI callback receives worker output. The original socket frames may have a
different shape. The HTTP example also contains an uppercase `CIDEvent`
object. Casing alone cannot identify a transport. The notification indicator cannot
establish that zone state changes reach this client.

## Bounded HTTP read on panel A

On the DS-PWA96-M-WE running V1.2.9 build 230711, a single authenticated
GET to `/ISAPI/Event/notification/alertStream` without a query returned
HTTP 200 and multipart content. A limited in-memory sample of 2,944 bytes
ended mid-stream. Review showed that the initial parser could count unknown
event types as events and combine fields from separate records. Discard its
preliminary counts. This check establishes HTTP transport availability only.
No state change was requested and no raw payload was retained.

## Next evidence to collect

1. Prioritize the documented HTTP stream. Record the model, build, HTTP status,
   content type and whether the stream produces heartbeats or event messages.
   Revisit the worker only if a client actually loads it or a later capture
   satisfies both conditions above.
2. During ordinary use, record the transport, message type, field names
   and relative timing for a normal contact or PIR state change visible in
   polling. Keep credentials, raw frames, identifiers and images private.
   No reporting configuration changes are needed.
3. Keep HTTP and any future WebSocket observations separate. Check whether
   the source identifies a zone, reports both transitions, duplicates messages
   or replays history on reconnect. Record inconclusive runs explicitly.
4. Before proposing a listener, test disconnect, resubscription, duplicate
   suppression, unload and reconciliation with the next successful poll.
   The integration should remain usable if event delivery stops.

## GitHub evidence and product decision

The [Node-RED implementation](https://github.com/Supergiovane/node-red-contrib-hikvision-ultimate/blob/cd76ed539aa1cc8bf68e2e5be5b4c3d93c5b0770/nodes/AXPro-config.js#L269)
opens the HTTP stream and [reads zone status separately](https://github.com/Supergiovane/node-red-contrib-hikvision-ultimate/blob/cd76ed539aa1cc8bf68e2e5be5b4c3d93c5b0770/nodes/AXPro-config.js#L435-L458).
Its [CID handling](https://github.com/Supergiovane/node-red-contrib-hikvision-ultimate/blob/cd76ed539aa1cc8bf68e2e5be5b4c3d93c5b0770/nodes/hikvisionUltimateAxPro.js#L31-L55)
does not establish push delivery of [disarmed PIR motion](https://github.com/petrleocompel/hikaxpro_hacs/issues/2).
[HACS PR #216](https://github.com/petrleocompel/hikaxpro_hacs/pull/216) handles
triggered areas in polled state. None of the five open HACS PRs reviewed
on 2026-12-15 supplies a live listener.

Prioritize verification of discrete alarm notifications. The
offline probe in the companion library checkout recognizes
`zoneAlarmTamper` and withholds raw values. See the [staged listener
plan](ALPHA_7.md#live-alarm-plan). Keep normal polling active
and defer continuous listening until the evidence and load checks pass.
