# AX Pro v4 Alpha 6 plan

Baseline `aeb1457` on HACS branch `v4`. The [Alpha 5 measurements](ALPHA_5.md#field-verification-on-ha-202623)
cover 243 accepted refreshes. The operator attributed two additional failed
cycles to a router update and restart. Keep the existing refresh interval,
entry identities, commands and client pin `hikaxpro==2.3.1`.

## 1. Prefer the host AC reading

On each cycle, including setup, use a current boolean `ACConnect` from the
supported host shapes. Both true and false qualify. Skip the direct AC
request in that case and clear any previous standalone value. Otherwise
make the existing direct read once. Never reuse an earlier host reading.
Keep five logical reads on the normal path and six on fallback.
Report a deliberate skip separately from failure, missing data and a real
comparison. Omit skipped calls from timings and sample denominators.

## 2. Verify changing peripheral and battery data

Keep both direct reads authoritative. Measure whether the host and direct
sections agree across changes to meaningful fields for the same device.
Use adjacent accepted, nonempty matching pairs, with independent decisions
for each section. Ignore reordering, labels and metadata. Break continuity
on a failed cycle or inconclusive evidence. Keep only anonymous totals.

Prepare a per-section choice for offline testing. A future host-backed
path needs complete, well-formed data for each section and an independent
direct fallback. Missing, malformed, empty or ambiguous sections remain
on direct reads. Do not enable the three-read path until there is evidence
of freshness during real changes on both models.

## 3. Explain failed reads

Distinguish timeouts, transport, HTTP, response parsing and other errors
with fixed labels and bounded counters. Separate optional read errors from
whole refresh failures. Count a failed attempt once. Exclude cancellations
and discarded worker results. Keep responses, values, names, URLs,
credentials and exception text out of diagnostics. Reset totals on reload.
Downloading diagnostics must issue zero reads.

## 4. Fault evidence

Compare the supplied offline schemas and UI with the existing host fields.
Keep the aggregate count intact. Identify any missing evidence for mapping
individual categories. No new fault query, inferred cause or panel command.

### What the current host response can establish

The supplied Security Control SDK Developer Guide V6.1.5.X defines
`AlarmHostStatus.HostStatus.ACConnect` as a boolean. It also documents
`AlarmHostStatus.CommuniStatus.mobile` as `normal` or `break` for the
mobile connection across GPRS, 3G and 4G. The supplied UI file
`12_chunk.1bdd4308ddf3fcf140bf.js` uses that field for its
`mobileNetworkException` filter. This supports a future connection
diagnostic. It does not identify a specific network generation or tell
us which conditions contribute to `faultNum`.

The guide describes `HostStatusCap.isSptSubSysFault` as a capability.
It supplies no current fault list. The separate `ArmStatusList` schema
also uses `shortCircuit` for a triggered zone. As in the
[earlier fault investigation](ALPHA_5.md#what-the-supplied-files-establish),
there is no verified association with an open contact. Keep Activity,
contact state and the host fault count independent. A future mapping
needs a completed list of fault categories paired with the operator's
UI label during a naturally occurring condition.

Offline guide page IDs are `1EE9C20E-87B5-4A32-8992-378820E42C8B`
(host), `4FEB1EC5-CD66-4A81-88D3-AD5C3459B81C` (communications),
`B3781633-3021-4FF7-961D-81766C8E5605` (capabilities) and
`B251F6D3-B2A2-485C-80AF-B87B44E146F6` (partition status).

## Verification

The [local preview](V4.md#what-changes-in-400-alpha6) passed 808 tests
on each of HA 2025.12.5 and 2026.2.3 with zero network attempts. Both
versions also passed registry migration, restart and restore checks and
loaded a standalone copy of the integration. The tests cover transitions
between five and six reads, recovery, isolation, malformed data and privacy.

Review found that a candidate host peripheral section could pass the offline
check despite invalid metadata. The evaluator now validates the complete
section with the wire model and checks remote rows individually. A live
comparison also yields `unavailable` when the parser rejects a section or
drops a remote. Regression cases cover invalid output tamper flags, repeater
names and remote serial fields.

## Field results

The two operator exports from HA 2026.2.3 running Alpha 6 cover 112
successful refreshes per panel. Both report zero failed cycles, empty
optional error counters and a successful last refresh with five reads.

| Measurement | DS-PWA96-M-WE | DS-PWA96-M2H-WE |
| --- | ---: | ---: |
| Valid host AC and skipped direct AC | 112 / 112 | 112 / 112 |
| Peripheral list matches | 112 / 112 | 112 / 112 |
| Matched peripheral changes | 0 | 0 |
| Hub battery list matches | 112 / 112 | 111 / 112 |
| Matched hub battery changes | 0 | 14 |
| Mean refresh time | 172.85 ms | 174.50 ms |
| Mean host read | 99.65 ms | 102.66 ms |

Across 224 cycles the integration avoided 224 standalone AC reads.
That gives 1,120 logical reads compared with 1,344 for the same number
of six-read cycles. These counts exclude HTTP retries and setup metadata.
The [Alpha 5 samples](ALPHA_5.md#field-verification-on-ha-202623) had
slightly higher mean cycle times, although their mean host reads were
faster. These separate observation windows cannot isolate the effect on
latency. The live samples did not exercise the AC fallback.

The M2H battery sources agreed across 14 observed transitions. They also
differed once and matched on the latest refresh. The comparison includes
all battery fields and their types. The counters cannot identify the
field, determine which source changed first or establish a battery fault.
Neither panel showed matched peripheral changes. The M-WE battery had
no matched changes either. Static agreement alone cannot verify freshness.

Keep both direct reads enabled. For the next validation, distinguish
differences in battery percentage, voltage, status, inventory and other
fields with fixed counters. Check for agreement on the next regular
refresh without extra requests, identifiers or raw readings.
