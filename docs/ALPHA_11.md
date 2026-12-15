# AX Pro v4 Alpha 11 · Zone and arming details

Enable [live events](ALPHA_10.md) on the selected panel. An entry that
already uses the listener continues to use it after upgrading. No new
login, command, status query or polling change is required for an event.

## Panel events in Home Assistant

The existing **Panel events** entity keeps its entity ID, unique ID, time
of receipt, `sequence` and both `event_type` values. Each delivery starts
with fresh attributes. The optional fields describe only that delivery.

| Attribute | Present when | Value |
| --- | --- | --- |
| `zone_id` | `zone_alarm_tamper` and one matching zone in this panel's current inventory | Numeric AX Pro zone ID, including zero |
| `area_id` | Either category and a known area on this panel | Numeric partition ID |
| `direction` | `arm_and_disarm` with a recognized, unambiguous code | `arm` or `disarm` |
| `arming_mode` | The code also specifies a mode or automatic operation | `away`, `stay` or `automatic` |

For example, a delivery with `event_type=arm_and_disarm`, `direction=arm`
and `arming_mode=stay` reports stay arming. A later delivery with
`event_type=zone_alarm_tamper` and `zone_id=0` refers to zone 0. The latter
carries no arming direction. The combined alarm/tamper type alone cannot
identify a specific cause.

When filtering events in automations, inspect the attributes of the
triggering state, for example `trigger.to_state.attributes.get('direction')`.
Another message can replace the entity's latest attributes immediately.
Treat an absent field as unknown. Do not treat a restored timestamp as a
fresh delivery. Current alarm state still comes from regular polling.

## What the mapping can establish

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

## Verification and privacy

Home Assistant may record the numeric IDs and action in local event
history. The integration leaves panel messages, user names, zone names
and raw codes out of event attributes. The diagnostics download includes
only totals under `data.live_stream.detail_counts` for these details.

- `zone_matched` and `zone_unresolved` count zone events with and without
  a confirmed zone.
- `arm`, `disarm` and `direction_unknown` count the three possible outcomes
  for arming messages.

Each accepted message increments one of those counters after duplicate
filtering. Their sum should equal `live_stream.events`. Multiple distinct
messages can describe a single operation. Counters survive reconnects and
reset on entry reload or HA restart. A manual observation uses a separate
path and does not populate them.

For a field check, compare **Panel events** with a known event on the same
panel. Verify the panel's zone ID and the direction on adjacent messages
from HA history. The latest entity state alone only shows the last message.
An anonymous diagnostic download can confirm how often decoding succeeded,
but it cannot verify which physical zone reported an event.
