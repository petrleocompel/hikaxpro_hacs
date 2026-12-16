# AX Pro development and field evidence

Use the [migration guide](V4.md) for an existing installation, the
[diagnostic guide](DIAGNOSTICS.md) for polling and the [live event guide](LIVE_EVENTS.md)
for listener setup and automation examples. The [original preview notes](https://github.com/petrleocompel/hikaxpro_hacs/tree/v4.0.0-beta.1/docs)
remain available at the beta tag.

## Offline checks

From the repository root, use a fresh Python 3.13 environment for each
Home Assistant version. Run the following with `2025.12.5` and repeat
with `2026.2.3`. Only installing dependencies needs network access.

```bash
python -m pip install -r test_requirements.txt "homeassistant==2025.12.5"
python -B -m tools.check_offline
python -B -m tools.check_v4_registry
```

- Keep the client pin in the [manifest](../custom_components/hikvision_axpro/manifest.json)
  and [test requirements](../test_requirements.txt) in sync. Exercise login,
  lockouts and rejected requests with synthetic responses only.
- The [registry rehearsal](../tools/check_v4_registry.py) uses real HA
  registries in temporary storage. It checks migration, ambiguous ownership,
  rename, disabled rows, restart and reopening a pre-upgrade copy. It cannot
  verify a household backup or recorder history. To check a private copy,
  follow the [registry preflight](V4.md#check-copied-registries).
- [Lifecycle tests](../tests/test_ha_lifecycle.py) exercise two entries with
  in-memory clients, late discovery, refresh failures, cleanup and reload.
  [Live tests](../tests/test_live_ha.py) cover delivery, restore, isolation
  and both documented automation templates. Keep the example aliases unique.
- Keep fixtures synthetic. Avoid logging credentials, panel responses, raw
  event bodies or personal identifiers. In diagnostics use fixed labels and
  aggregate counters. A download must never initiate panel requests.

## Field evidence

Two panels returned HTTP 200 for device information, four capability reads
and four status reads. Both run **V1.2.9 build 230711** on hardware `0x1000`.
This is a comparison of models on one build. It gives no evidence about the
stability of newer firmware.

| Observed structure | A · DS-PWA96-M-WE | B · DS-PWA96-M2H-WE |
| --- | --- | --- |
| Common zone | `passiveInfraredDetector` (`0x00001`) | Same |
| Other zone variants | `wirelessGlassBreakDetector` (`0x00018`) | `wirelessExternalMagnetDetector` (`0x00028`) and `other` with `localTransmitter` |
| Populated peripheral lists | `RemoteList` | `RemoteList`, `RepeaterList`, `OutputList` |
| Remote model | `0x81000` | `0x81000` |
| Additional host fields | No extra supply fields | `smokeDetectorPowerSupply`, `powerSupply` |

Both summaries have empty `CardReaderList`, `TransmitterList`,
`OutputModList`, `SirenList` and `KeypadList`. Neither includes
`ExtensionList`. The summaries collapse duplicate shapes and replace most
values with types. They cannot establish counts, live states, units, timing or
event delivery. Use hand-written synthetic test data with realistic types.

## Polling decisions

One set of two diagnostic exports covered 112 successful refreshes per
panel. All 224 used host AC power without a separate AC read. Keep the
[standalone fallback](DIAGNOSTICS.md#polling-and-power) for other responses.

| Section | M-WE matches | M2H-WE matches | Matched changes on M-WE / M2H-WE |
| --- | --- | --- | --- |
| Hub batteries | 112/112 | 111/112 | 0 / 14 |
| Peripherals | 112/112 | 112/112 | 0 / 0 |

Those exports cannot identify the differing battery field or which source
led. Neither panel provided a peripheral transition during consecutive
matches. Ordinary zone activity and button presses do not count as changes
in peripheral readings. Keep direct reads for both sections until changes,
missing fields, stale data and recovery have been checked on both models.
Use [comparison counters](DIAGNOSTICS.md#comparing-sources) for new observations.

## Event stream

The integration listens to `/ISAPI/Event/notification/alertStream` over the
existing local HTTP session. The [parser](../custom_components/hikvision_axpro/stream_parser.py)
accepts multipart JSON and XML. Live delivery requires an active `cidEvent`
with a recognized nested `CIDEvent` or `cidEvent` type. Heartbeats such
as `videoloss` with `inactive` are excluded. Compare [manual test results](LIVE_EVENTS.md#manual-test)
with normal polls when checking new firmware.

The web UI's receiver worker is a separate path. Its startup checks
`deviceType == NetworkReceiver` and `isSupportAlarmInfoSearch`. Both
sampled capability responses lacked the latter flag. The separate
`isSptLogSearch` flag enables no such branch. The UI showed no switch
for this worker. A 404 for the worker does not establish HTTP stream support.

### CID mapping

The Hikvision Device Network SDK Security Control guide V6.1.5.X, section
`JSON_EventNotificationAlert_SecurityCPAlarmEventMsg`, defines `CIDEvent.zone`
as the zone number, `system` as the partition number and `trigger` as a
time. The parser reads only the same active record's direct fields.
Numbers are matched exactly, without shifting between numbering systems.
There is no lookup against another panel, a detector channel or a zone name.
An unavailable inventory or failed poll withholds inventory-derived IDs.

The [AX PRO manual, appendix G](https://assets.hikvision.com/prd/public/all/doc/m000038126/UD25814B_Baseline_AX-PRO-_User-Manual_v2.0.1_20241024.pdf#page=141)
lists the following code meanings for DC-09 reporting. Firmware-specific delivery on
the local HTTP stream still needs field verification.

| `code` or `standardCIDcode` | Direction | Mode |
| --- | --- | --- |
| 1401 | `disarm` | Omitted |
| 3401 | `arm` | `away` |
| 3441 | `arm` | `stay` |
| 1403 | `disarm` | `automatic` |
| 3403 | `arm` | `automatic` |

Only an active `armAndDisarm` record can supply direction. If both code
fields occur, they must agree. Unknown, malformed or conflicting codes
leave the general event intact. Arrival order, timing, free text and the
previous alarm state never determine direction.

## Open questions

- Confirm whether the stream reports motion while disarmed on each firmware
  family ([#143](https://github.com/petrleocompel/hikaxpro_hacs/issues/143)).
  A generic PIR token alone cannot identify the originating zone.
- Before adding history to Home Assistant, verify log search pagination,
  short pages, time zones and privacy. Keep it separate from periodic reads.
- Evaluate [managed bypass](https://github.com/petrleocompel/hikaxpro_hacs/pull/207)
  and [mode visibility](https://github.com/petrleocompel/hikaxpro_hacs/pull/122)
  separately from authorization. Validate [siren support](https://github.com/petrleocompel/hikaxpro_hacs/pull/164)
  with representative populated data.
