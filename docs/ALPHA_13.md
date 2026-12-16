# AX Pro v4 Alpha 13 · Arming and disarming summary

A single action on a panel with 17 areas can produce 17 separate reports.
Use **Arming and disarming summary** on the panel for one notification per
group of reports. The entity appears when [live events](ALPHA_10.md) are
enabled. No further setup or extra connection is required.

**Panel events** still delivers every accepted report immediately.
[Alarm and tamper events](ALPHA_12.md) stay independent of the grouping
timer. Polling still supplies the current panel state.

## Reading a summary

The event time is when Home Assistant published the group. The optional
mode and area numbers come from [validated reports](ALPHA_11.md) on the
same connection and panel.

| Attribute | Example | Meaning |
| --- | --- | --- |
| `event_type` | `arm` | Direction reported by the panel, either `arm` or `disarm` |
| `area_ids` | `[0, 3]` | Sorted IDs of the areas observed in this group |
| `area_count` | `2` | Number of distinct reported areas |
| `arming_mode` | `away` | Optional mode, one of `away`, `stay` or `automatic` |
| `sequence` | `1` | Local group number since entity setup |

Before the first summary the state may be unknown. HA can restore the
previous summary on restart. A restored timestamp is historical. The
integration does not replay reports or recover an unfinished group after
a reload.

## Grouping rules and limits

The summary receives reports after exact duplicate filtering. It publishes
after 1.5 seconds without another eligible report or 10 seconds from the
first report, whichever comes first. A group can contain up to 256 areas.
A new direction, mode change or repeated area starts a separate group.
An unrecognized action or unresolved area closes the previous group and
remains visible only in **Panel events**. An alarm does not delay a summary
or reset its timer.

A reconnect separates groups. A disconnect can leave a partial summary.
Removing the entity cancels its pending work. Summary publication does not
increment the existing stream counters. HA history can store the numeric
area IDs. No raw CID record or user name is included.

Grouping uses timing because the integration has no verified operation
identifier. Two closely spaced actions on different areas can merge, and a
pause can split one action into multiple summaries. The list shows only
the areas whose reports arrived. Never use a summary as confirmation that
every area changed state.

## Example local notification

Replace the example entity ID with the summary entity on your panel.
Use a state trigger without an attribute filter so consecutive actions
with the same direction are both visible. Read the triggering state to
keep each queued notification associated with its own report.

```yaml
alias: AX Pro area summary
triggers:
  - trigger: state
    entity_id: event.example_arming_summary
conditions:
  - condition: template
    value_template: >-
      {{ trigger.from_state is not none
         and trigger.from_state.state != 'unavailable'
         and trigger.to_state is not none
         and trigger.to_state.state not in ['unknown', 'unavailable']
         and trigger.to_state.attributes.get('event_type') in ['arm', 'disarm']
         and (trigger.from_state.state != trigger.to_state.state
              or trigger.from_state.attributes.get('sequence')
                 != trigger.to_state.attributes.get('sequence')) }}
actions:
  - action: persistent_notification.create
    data:
      title: AX Pro
      message: >-
        {% set report = trigger.to_state.attributes %}
        {{ 'Arming' if report.event_type == 'arm' else 'Disarming' }}
        reported for {{ report.area_count }} area{{ 's' if report.area_count != 1 else '' }}
        ({{ report.area_ids | join(', ') }}).
mode: queued
```

## Verification

The offline HA test sends 17 paired arming reports, a paired zone report
and 17 paired disarming reports. Expect 35 accepted panel events, 35
suppressed duplicates, two summaries and one alarm preserved on both
the panel and the matching detector. The example notification is tested
for restoration, attribute changes and two reports in the same millisecond.
