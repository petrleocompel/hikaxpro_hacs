# AX Pro v4 Alpha 5 plan

Baseline `2f4baef` on the HACS `v4` branch. The [Alpha 4 measurements](IMPLEMENTATION_PLAN.md#alpha-4-field-observations) cover one refresh per model. Keep the six logical reads, polling interval, library pin, existing entity IDs, command behavior and alarm policy unchanged.

## 1. Local wired zone activity

- Add a generic Activity binary sensor for confirmed local wired zones with detector type `other` and access module `localTransmitter`. The user observed ordinary activity on M2H zones with these status transitions. The physical detector type remains unknown.
- Map `trigger` to on and `online` to off. Make any other status, failed refresh or missing zone unavailable. Recover on the same entity after a valid reading.
- Reuse the zone device and entry-scoped identity. Discover late fields without duplicating entities. Exclude wireless detectors, external modules and outputs.
- Verify zero IDs, duplicate names on two entries, status transitions, disappearance, recovery and no extra I/O. Short activity between polls may be missed.

## 2. Independent AC diagnostics

- Classify the direct AC read and the host AC field independently before applying the existing fallback. Separate missing or unusable data from recognized values. Preserve the existing AC entity and comparison semantics.
- Export only fixed labels, with no power state, response values, addresses or exception details. Verify missing sections, malformed values, direct failures and boolean false.

## 3. Communication statistics

- Accumulate per-entry refresh results, elapsed times and comparison outcomes across ordinary refreshes. Include the initial accepted snapshot. Count failed polls separately. Exclude cancelled and abandoned results from successful samples.
- Keep bounded in-memory aggregates. Reset on reload and provide a fresh copy in diagnostics. Preserve the previous last-success fields and keep failed exports free of stale readings.
- Verify isolation, correct denominators, failure recovery, privacy, timeouts, six reads per successful cycle and zero reads for a diagnostic download. Measurements alone cannot prove freshness.

## 4. Fault details

- Inspect the supplied ISAPI guide and UI files offline. Identify the documented query, request shape and evidence for mapping fault categories, including open zones and mobile communication.
- Preserve the panel summary and count. Do not infer causes from a count, suppress a fault, call a new endpoint or publish raw fault text. Document what still requires a verified response.

### What the supplied files establish

The Security Control SDK Developer Guide V6.1.5.X (2022-03-11) describes
`POST /ISAPI/SecurityCP/status/systemFault?format=json` as a query for
system and partition faults. The request is `JSON_SubSysList` and the
success response is `JSON_ArmFault`. This is separate from the host
status read used for the current count.

The bundled UI's `getFaultRePack` in `default~root-application_chunk.eb978459b1d446ce12f7.js`
builds a list of `SubSys.id` values and adds `operationStatus` with the
value `disArm`. That extra field is absent from the guide's request schema.
The response schema distinguishes `checking` and `checked`. Neither the
schema nor the UI establishes that the result will match the current
host fault count on both models.

| Reported condition | Evidence in the guide | Remaining uncertainty |
|---|---|---|
| Mobile connection | `ArmFault.SysFault.FaultList[].Fault.info` includes `3GAbnormal`, `GPRSAbnormal` and `SIMCardAbnormal` as distinct codes. | The operator's 3G message has no paired response to confirm its code. |
| Open zone | `ArmFault.SubSysFaultList[].SubSysFault.FaultList[].Fault` has a `type` and a `ZoneList`. The guide describes `shortCircuit` as a triggered zone. | A triggered zone does not establish an open contact. No verified mapping for the displayed message is available. |

Keep the details out of polling. Future evidence should be limited to the
response shape, completion status and known category codes from a naturally
occurring fault with a matching UI label. Omit names, identifiers and free
text. An incomplete list cannot establish that a fault has cleared.

Guide page IDs for offline lookup are `B5901650-4E5E-49E0-8E42-4E06332A1CDF`
(query), `CEA68237-B5AF-4ED5-9E22-9A79CFBA71DF` (request) and
`63509651-9C35-4AD9-BA67-CB559F9C4108` (response).

## Offline verification

The [local preview](V4.md#what-changes-in-400-alpha5) keeps the client at
`hikaxpro==2.3.1`. On each of HA 2025.12.5 and 2026.2.3, the offline suite
passed 594 tests with zero network attempts. The registry migration,
restart and backup rehearsal passed on both versions. An isolated copy
of the component also imported successfully on both versions.

Review found that the configuration parser's compatibility default
`other` could create Activity without a reported detector type. The
fix preserves the fallback for existing consumers and separately tracks
whether the mapping was reported and parsed. The follow-up review verified
the fix and found no further issues in the scoped changes.

Field verification remains open. After a separate deployment, compare
Activity with naturally occurring changes on M2H and collect one diagnostic
download per entry after several regular refreshes. The Alpha 4 exports
cannot establish which AC source was missing or invalid.
