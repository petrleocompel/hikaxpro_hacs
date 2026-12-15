# AX Pro integration plan

The [v4 roadmap and upgrade guide](V4.md) covers changes after 3.5.0.
The notes below describe the 3.x baseline and evidence for future work.

Baseline **3.4.4** (`5ba209d`) with **hikaxpro 2.3.1**.
P0 is implemented in 3.4.5. Version 3.5.0 adds remote battery diagnostics,
corrects the zone Armed display and preserves local output channel metadata.
The new paths have synthetic coverage. Live verification is pending.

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

## P0 · Correct panel diagnostics

[The coordinator](../custom_components/hikvision_axpro/__init__.py) stores the
full response from `host_status()`. Both samples have this structure, shown
with **synthetic fault values**.

```json
{
  "AlarmHostStatus": {
    "HostStatus": {
      "ACConnect": false,
      "tamperEvident": true,
      "faultNum": 2
    }
  }
}
```

In 3.4.4 the host sensor returned `"ok"` for this replay because it inspected
the outer dictionary. In 3.4.5 [the parser](../custom_components/hikvision_axpro/host_diagnostics.py)
extracts the nested host once while keeping the full response, including
`BatteryList` and `CommuniStatus`. Top-level `HostStatus` and flat status
objects still work.

- A reported problem overrides a healthy string, including across status keys.
  Without an explicit status, a healthy summary requires both zero faults and
  an explicit false tamper flag.
- [Host entities](../custom_components/hikvision_axpro/host_entities.py)
  register at setup and stay unavailable until their values are known.
  A later successful poll can restore them without a reload. The two new
  unique IDs include the config entry ID. Existing AC and host status IDs
  remain unchanged for compatibility.
- In Alpha 6, the AC sensor uses a current boolean `ACConnect` first. The
  fallback accepts documented `ACPowerStatus.connect`, legacy
  `AcPowerStatus.status` or flat `status`. Unknown values stay unavailable.

[Regression tests](../tests/test_host_diagnostics.py) cover both synthetic
panel shapes, missing and conflicting data, recovery and same-name panels.
[AC polling tests](../tests/test_host_first_ac.py) cover both request paths.
Still verify registry behavior and independent reloads on both panels.

## P1 · Remote battery diagnostics in 3.5.0

[The parser](../custom_components/hikvision_axpro/model.py) reads
`ExDevStatus.RemoteList[].Remote` and skips malformed records individually.
[Peripheral registration](../custom_components/hikvision_axpro/peripheral_entities.py)
links each remote to its panel by config entry, device kind and remote ID.
After setup, a coordinator listener adds previously unseen remotes on a
successful refresh. Missing remotes retain their existing entities.
The listener is removed on entry unload. No extra request is needed.

The low-battery sensor uses the two values from UI chunk 13. `normal` means
off and `lowPower` means on. Missing or unknown charge makes the sensor
unavailable. The operator confirmed that the binary indicator displays
Normal in Alpha 4. A naturally occurring low battery still needs verification.
Both original samples omit `chargeValue` and `status`. No battery percentage
can be inferred from this indicator. Button assignments describe configuration
and cannot establish button presses.

## Zone diagnostics and wired channels in 3.5.0

- [Armed](../tests/test_zone_armed_diagnostic.py) uses the HA lock convention.
  Update raw state checks following the [upgrade note](../README.md#zone-armed-diagnostic).
  Existing entity IDs and the panel's original flag remain unchanged.
- [M2H tests](../tests/test_local_wired_channels.py) cover a zone with
  `accessModuleType=localTransmitter`, no model and no charge, a wireless PIR
  and a relay. Output ID identifies the relay. The optional `moduleChannel`
  can differ from that ID. A local channel alone creates no transmitter device.

## P2 · Reduce duplicate polling without losing fields

A successful `_collect_status()` reads `subSystems`, `zones`, `exDevStatus`,
`host` and `batteries`. Alpha 6 adds `acPowerStatus` only if the host lacks
a valid AC reading. Setup metadata, authentication and HTTP retries are
outside this count.

In v4 Alpha 3, the [request-count tests](../tests/test_poll_sources.py)
exercise the pinned client using fake transport responses. Platform setup
reuses the initial snapshot. The [diagnostics comparison](V4.md#what-changes-in-400-alpha3)
records agreement, disagreement, empty data or missing evidence on each
successful refresh. Record these labels separately for each model during
read-only verification. Check freshness over naturally occurring changes
before choosing which status reads to remove.

Alpha 4 adds [refresh measurements](V4.md#what-changes-in-400-alpha4).
Compare `logical_reads`, `duration_ms` and `read_ms` with `poll_comparison`
for each panel at the normal interval. A late response is discarded after timeout.

### Alpha 4 field observations

The two operator-supplied diagnostic exports from HA 2026.2.3 each cover
one successful refresh. Both report schema 2 and six logical reads. Timings
are in milliseconds. The total includes parsing and individual timings
are rounded down. These samples cannot establish average latency.

| Read | DS-PWA96-M-WE | DS-PWA96-M2H-WE |
| --- | ---: | ---: |
| Areas | 19 | 22 |
| Zones | 13 | 15 |
| Peripherals | 19 | 20 |
| Host | 24 | 58 |
| AC power | 15 | 10 |
| Hub batteries | 8 | 9 |
| Complete refresh | 103 | 141 |

Both comparisons returned `match` for peripherals and hub batteries and
`unavailable` for AC. An unavailable comparison means at least one source
could not be interpreted independently. The HA power entity may still
have a valid reading through its usual fallback. The exports do not identify
the missing source or the reason.

[Alpha 5 field results](ALPHA_5.md#field-verification-on-ha-202623) cover
243 successful refreshes. The standalone AC read failed on every one,
and the host supplied a valid field each time. [Alpha 6](ALPHA_6.md) skips
that standalone read when the field is valid. The [Alpha 6 field results](ALPHA_6.md#field-results)
confirm 224 skips in 224 successful cycles. Retain the five-read path
while investigating one M2H battery difference and collecting evidence
of matching changes for peripherals and the M-WE battery. Do not trigger
extra requests to obtain samples.

The operator explained the panel fault reports. Keep the aggregate count
faithful to the panel. The count alone cannot identify individual causes.
On M2H, the operator confirmed ordinary activity during observed
`online` and `trigger` transitions on zones without a motion entity.
All 13 generic Activity sensors matched their paired zone statuses. A polled
snapshot can miss short transitions. The [fault evidence](ALPHA_5.md#what-the-supplied-files-establish)
explains why a local activity reading cannot identify the cause of a host fault.

| Candidate | Evidence and decision |
| --- | --- |
| Peripherals | The two `ExDevStatus` summaries match the corresponding host sections. Compare values and freshness before using host data first. |
| AC and hub batteries | Compare `ACConnect` and `BatteryList[].Battery` against their direct responses. Check polarity, IDs, percent and voltage scale. |
| Subsystems | Both host copies omit `SubSys.delayTime`. Keep the direct read. |
| Zones | A's host copy omits `InputList[].pulseNum` and `timeout` on the glass-break device. Keep the direct read. |

Consider **three reads** for host, subsystems and zones only after independent
AC validation and confirmation of freshness for every reused section.
Distinguish an empty list from a missing or malformed section. Fall back only for the affected section. Test incomplete host data,
host failure, supported empty lists and recovery on the next refresh.
Measure response sizes and refresh time on both models at the existing scan
interval. Keep the original path available for firmware with partial responses.

## P3 · Expand coverage as evidence arrives

| Area | Next step | Decision criterion |
| --- | --- | --- |
| Local wired channels | Compare B's existing entries against the UI after a reload. | Check stable IDs and absence of battery entities for the wired zone. |
| Communication | Review `CommuniStatus.wired`, `wifi`, `mobile`, `cloud` and signal fields. | Confirm status vocabulary and units before assigning HA classes. Omit network names. |
| Other peripherals | Collect synthetic examples based on populated reader, transmitter and output module lists. | Validate available fields per family before registering entities. |
| Capability handling | Reuse the library's capability methods once published. | Cache at setup. Test missing, false and true separately. Both panels omit `isSptSirenCtrl`. |
| Events | Follow [the event transport investigation](ALERTSTREAM_RESEARCH.md). | Require evidence of useful local events, reliable reconnection and polling fallback. |

For each change, run the focused parser and entity tests plus the integration
suite. Test both config entries together and reload one independently. Keep
the dependency pin until a change requires a published library release.
