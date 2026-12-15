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

## Acceptance

Exercise transitions between five and six reads, recovery after network
loss, malformed data, concurrent entries, privacy and statistics. Run the
offline suite and registry migration, restart and restore checks on HA
2025.12.5 and 2026.2.3. Resolve review findings before completing the
local preview. Deployment and live validation are separate steps.
