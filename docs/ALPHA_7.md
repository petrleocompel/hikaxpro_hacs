# AX Pro v4 Alpha 7 and next steps

The baseline is HACS `86cea75`. Keep the library at `hikaxpro==2.3.1`,
the configured scan interval and the current five or six logical reads.
This preview adds diagnostics. Live event delivery and changes to existing
identity rules have separate acceptance checks below.

## What the two Alpha 6 exports tell us

The [field results](ALPHA_6.md#field-results) cover 112 successful refreshes
per panel. All 224 avoided a standalone AC read. Continue reading batteries
and peripherals directly. Both comparisons use sections of the same host
response already collected for AC.

- **Hub batteries.** The M2H matched on 111 refreshes, including the last
  one. The one difference compares the two sources within one refresh.
  The 14 matched changes compare consecutive refreshes in which both sources
  agreed. The M-WE matched on all 112 and had zero matched changes. Alpha 6
  cannot recover the differing field, the direction or the lead time.
- **Peripherals.** Both matched 112 times and neither recorded a change
  in an eligible reading across consecutive matches. The M-WE had two
  remotes. The M2H had three remotes, two outputs and a repeater. Examples
  include a remote's low battery indication, an output switching on or off,
  or a change in repeater signal, supply, temperature or status. Button
  presses and ordinary wired zone Activity are outside this comparison.

## Alpha 7 diagnostics

The panel device gains diagnostics from the existing
`AlarmHostStatus.CommuniStatus` object. The Security Control SDK
`JSON_CommuniStatus` and `JSON_AlarmHostStatus` describe these fields.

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

### Reading the next diagnostic download

Download before a reload or restart. The following `poll_statistics`
counters are local to one entry and reset with the coordinator.

- `battery_differences` counts `percent`, `voltage`, `status`, `inventory`,
  `order` and `other` once per affected category per differing poll. Compare
  shared IDs using strict JSON types, including missing versus null. Order
  applies to identical ID sets. Malformed or duplicate IDs give an
  unavailable comparison. Several categories may change in a single poll.
- `battery_match_after_difference` counts a difference immediately followed
  by a match. A failed refresh or unavailable comparison breaks the pair.
  A match later on cannot tell us which source led.
- `matched_change_fields` explains `matched_changes` by fixed reading name,
  e.g. `hub_batteries.voltage` or the key `Remote.charge` under `peripherals`.
  Each changed field counts once per pair even when several devices change.
  Only observed fields appear. No IDs, readings, event times or user names
  are stored in the counters.

Use normal activity for validation. Confirm the five-read path, successful
refreshes and agreement following a difference. Avoid deliberate outages,
alarm tests and extra requests. Evaluate each source independently on both
models before considering another reduction.

## Live alarm plan

1. **Establish the message shape.** [The #143 example](https://github.com/petrleocompel/hikaxpro_hacs/issues/143#issuecomment-2539078982)
   shows an active `cidEvent` with `CIDEvent.type = zoneAlarmTamper` while
   armed. The offline probe recognizes the token and field names. Check
   naturally occurring traffic with a bounded, opt-in read on one panel
   at a time. Compare anonymous counts with ordinary HA observations.
   Keep the evidence for alarm notification separate from disarmed
   contact, PIR and wired activity. A quiet capture is inconclusive.
2. **Build the reader in the library.** Use a dedicated streaming connection
   with explicit connection and idle deadlines, bounded multipart buffers,
   safe JSON/XML decoding, close on cancellation, and limited reconnects
   with backoff and jitter. Test split frames, attachments, unsupported
   messages, repeated events, replay on reconnect, heartbeat-only traffic,
   authentication failure and cancellation offline. Check session coexistence
   before enabling a sustained connection. Stop on repeated authentication
   errors. Keep the coordinator's worker lock free.
3. **Observe before publishing.** After a tested client release, add an
   opt-in, default-off listener per HA entry. Start with anonymous counters,
   one panel, and no refresh on receipt. Verify unload, reload, normal polling
   latency, failure counts and recovery during a full day of ordinary use.
   Repeat on the second model. Disable the listener if it interferes with
   polling. No reporting settings or command paths change.
4. **Publish a discrete event only after verification.** Require evidence
   of a fresh record, event family, zone identity, duplicate handling and
   replay boundaries. Prefer an HA event entity tied to the verified device.
   Leave the alarm panel state to regular area reads. A repeated CID, silent
   stream, inactive envelope or shared `armAndDisarm` token cannot establish
   an alarm reset or a specific command. Keep disarmed motion on zone polling
   until both trigger and restore have independent evidence.

See [the stream investigation](ALERTSTREAM_RESEARCH.md) for the HTTP,
WebSocket and Node-RED evidence. Do not shorten polling based on a fast
individual read alone.

## Preserving registered IDs

[PR #206](https://github.com/petrleocompel/hikaxpro_hacs/pull/206) addresses
same-name panels. Keep hardware addresses out of new user-visible IDs.
Use an existing registry row as the boundary for each entity. A single
installation can contain both old and newly discovered entities.

- **Current behavior through Alpha 7.** Valid `entity_id` values survive.
  The Alpha 1 migration still rewrites recognized 3.x internal `unique_id`
  prefixes to the config entry ID. Users requiring byte-for-byte retention
  of 3.x keys should wait for the compatibility change. Existing v4 keys
  stay as registered.
- **Existing rows in the proposed upgrade.** Reuse the preflight planner to
  resolve each canonical key to its registered `unique_id` without rewriting
  it. Check the entry, domain, integration, suffix and device ownership,
  including disabled rows. Apply the same lookup on setup and late discovery.
  Stop before writes on duplicate targets or ambiguous hub/zone ownership.
  Keep valid `entity_id`, names, areas, device links, history and disabled
  settings. Retain the existing invalid-slug repair. Never reconstruct
  an old key from a mutable panel name or revert a previously migrated row.
- **New rows only.** Use the stable entry-scoped internal key plus device
  kind, local ID and measurement. Use HA device-based naming for suggestions,
  e.g. `binary_sensor.kitchen_pir_motion`. Resolve the zone name consistently
  from configuration, status, then a numeric fallback such as `Zone 0`.
  Keep valid fallbacks for empty slugs, handle collisions with HA's registry,
  and preserve existing alarm panel identities. Keep the new key stable
  across subsequent renames.
- **Acceptance.** Exercise real HA registries on both supported test versions
  with old and migrated rows together, two identical panel names, disabled
  and renamed entities, ID zero, a new optional field, Unicode names,
  ambiguous battery suffixes and a restart. Confirm zero changes to valid
  existing IDs, no duplicates, and the same result in the offline upgrade
  checker before enabling the new policy.
