# AX Pro integration plan

Baseline **3.4.4** (`5ba209d`) with **hikaxpro 2.3.1**.
Fix the host summary first, then expose remote battery status. Both changes
can use data the coordinator already fetches. The work below is planned.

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

[HikHostStatusSensor._value()](../custom_components/hikvision_axpro/host_entities.py)
looks for `HostStatus` at the top level, then inspects the outer dictionary.
The current method returned `"ok"` in an isolated replay with the synthetic
values above on both sample structures. The exports hide the actual fault
values. This finding concerns the diagnostic sensor only.

1. Add regression tests for the nested response, the existing top-level
   `HostStatus` and flat status forms, empty data and unexpected types.
2. Extract the nested host object once. Keep sibling `BatteryList` and
   `CommuniStatus` available. Preserve existing entity identifiers and explicit
   status strings. When no meaningful health field exists, report unavailable.
   Only report a healthy summary from explicit evidence. Test zero and false
   separately from missing values.
3. Expose `faultNum` as a diagnostic count and `tamperEvident` as a separate
   binary sensor when present. Ensure a positive fault count or active tamper
   cannot yield a healthy summary. Keep these diagnostics independent of the
   alarm control panel state.
4. Check the existing AC sensor against the standalone response.
   The guide describes `ACPowerStatus.connect` with `normal` and `break`.
   The current sensor reads `AcPowerStatus.status` or flat `status`.
   Neither panel's standalone response was captured. Test both spellings and
   the observed Boolean `AlarmHostStatus.HostStatus.ACConnect` as a fallback.
   A missing or unrecognized value must stay unknown.

**Acceptance** — the replay never reports `ok`, the existing AC and host
unique IDs survive reload, optional data can disappear without failing the
coordinator, and the refresh makes no additional requests.

## P1 · Remote battery diagnostics

[The parser](../custom_components/hikvision_axpro/model.py) already reads
`ExDevStatus.RemoteList[].Remote`. The coordinator currently indexes outputs,
sirens, keypads, repeaters and extensions. Add remotes to that path and follow
[the peripheral registration pattern](../custom_components/hikvision_axpro/peripheral_entities.py).

- Key devices by config entry, peripheral kind and remote ID. Test two panels
  with the same remote ID and two device kinds sharing an ID. Keep the device
  linked to the panel. Use a neutral name if no display name is supplied.
- Read `charge` from the existing response. UI chunk 13 distinguishes
  `normal` and `lowPower`. The exports only establish that the field is a
  string. Test both values, missing data and an unknown value. Show an
  unavailable low-battery sensor for an unknown state.
- Both samples omit `chargeValue` and `status` on remotes. Avoid fabricated
  percentages and online state. Button assignments describe configuration.
  They provide no evidence of button presses.
- Cover B's empty `subSystemList`, optional `SelKey.outputNo` and missing
  user association. Never expose usernames, key assignments or serial numbers
  as entity attributes. Replace raw peripheral response logging with summary
  logging, including error paths in `ExDevStatusResponse.from_dict`.

**Acceptance** — remote sensors survive a refresh, a missing remote becomes
unavailable, and existing output and repeater entities on B continue to update.
Use a test fixture with one malformed remote to verify isolation from other
peripherals. No dedicated remote request is needed.

## P2 · Reduce duplicate polling without losing fields

A normal successful `_update_data()` currently issues six logical status
reads. These are `subSystems`, `zones`, `exDevStatus`, `host`, `acPowerStatus`
and `batteries`. Setup, authentication, retries and command refreshes are
outside this count.

| Candidate | Evidence and decision |
| --- | --- |
| Peripherals | The two `ExDevStatus` summaries match the corresponding host sections. Compare values and freshness before using host data first. |
| AC and hub batteries | Compare `ACConnect` and `BatteryList[].Battery` against their direct responses. Check polarity, IDs, percent and voltage scale. |
| Subsystems | Both host copies omit `SubSys.delayTime`. Keep the direct read. |
| Zones | A's host copy omits `InputList[].pulseNum` and `timeout` on the glass-break device. Keep the direct read. |

The candidate steady state is **three reads** for host, subsystems and zones
when all required host sections are present and validated. Start with a
request-count test for the existing path. Compare paired, sanitized samples
before enabling reuse. Distinguish an empty list from a missing or malformed
section. Fall back only for the affected section. Test incomplete host data,
host failure, supported empty lists and recovery on the next refresh.
Measure response sizes and refresh time on both models at the existing scan
interval. Keep the original path available for firmware with partial responses.

## P3 · Expand coverage as evidence arrives

| Area | Next step | Decision criterion |
| --- | --- | --- |
| Local wired channels | Test B's zone without a model or battery and its output with `moduleChannel`. | Keep IDs stable. Never create a transmitter device from the channel type alone. |
| Communication | Review `CommuniStatus.wired`, `wifi`, `mobile`, `cloud` and signal fields. | Confirm status vocabulary and units before assigning HA classes. Omit network names. |
| Other peripherals | Collect synthetic examples based on populated reader, transmitter and output module lists. | Validate available fields per family before registering entities. |
| Capability handling | Reuse the library's capability methods once published. | Cache at setup. Test missing, false and true separately. Both panels omit `isSptSirenCtrl`. |
| Events | Follow [the event transport investigation](ALERTSTREAM_RESEARCH.md). | Require evidence of useful local events, reliable reconnection and polling fallback. |

For each change, run the focused parser and entity tests plus the integration
suite. Test both config entries together and reload one independently. Keep
the dependency pin until a change requires a published library release.
