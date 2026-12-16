# AX Pro v4 Alpha 12 · Last zone alarm or tamper

A short alarm can start and end between two successful status reads.
When [live events](ALPHA_10.md) are enabled, Home Assistant now keeps the
most recent alarm or tamper report on the panel and on its matching zone.
Arming and disarming reports cannot overwrite those timestamps.

## Where to look

| Entity | Device | What updates it |
| --- | --- | --- |
| Panel events | Panel | Every accepted live arming, disarming, zone alarm or tamper report |
| Last zone alarm or tamper | Panel | Every accepted live zone alarm or tamper report, including an unresolved zone |
| Alarm or tamper | Zone | Only a report with a confirmed ID for this zone on this panel |

Each event entity shows the local receipt time. The event type
`zone_alarm_tamper` combines two possible causes. A timestamp indicates
a past report. Use the existing alarm panel and binary sensors for current
status. A later disarm, a regular status read or a reconnect leaves the
alarm timestamps intact.

The first time you enable live events or upgrade, the new entities start
with an unknown value until they receive their first matching report.
There is no import of past alarms. Home Assistant can restore the most
recent timestamp and event attributes after a restart.

## Using the event in an automation

Choose the **Alarm or tamper** entity on the zone device if only one
detector matters. Choose **Last zone alarm or tamper** on the panel to
include reports from all zones, including unresolved ones. Listening to
both for the same action can produce two notifications for one report.

The example below creates a local Home Assistant notification. Replace
the example entity ID with the event entity from your installation. It
checks the triggering state so an unrelated attribute update or a restored
timestamp does not create a new notification.

```yaml
alias: AX Pro zone report
triggers:
  - trigger: state
    entity_id: event.example_last_zone_alarm
conditions:
  - condition: template
    value_template: >-
      {{ trigger.from_state is not none
         and trigger.from_state.state != 'unavailable'
         and trigger.to_state is not none
         and trigger.to_state.state not in ['unknown', 'unavailable']
         and trigger.to_state.attributes.get('event_type') == 'zone_alarm_tamper'
         and (trigger.from_state.state != trigger.to_state.state
              or trigger.from_state.attributes.get('sequence')
                 != trigger.to_state.attributes.get('sequence')) }}
actions:
  - action: persistent_notification.create
    data:
      title: AX Pro
      message: >-
        Alarm or tamper reported for zone
        {{ trigger.to_state.attributes.get('zone_id', 'unknown') }},
        area {{ trigger.to_state.attributes.get('area_id', 'unknown') }}.
mode: queued
```

## Delivery and privacy

- The listener filters exact duplicates once before delivering to the
  entities. A single report can update three entities while incrementing
  the diagnostic event count once. Each entity counts its own deliveries
  in `sequence` for the lifetime of that entity instance.
- The [Alpha 11 matching rules](ALPHA_11.md) still apply. The AX Pro
  zone ID can differ from a number in the display name. Check the linked
  device to identify the detector. An unresolved ID is omitted.
- The integration uses the same connection and polling schedule.
  Disabling live events stops delivery. Messages during outages or reloads
  may be missed. The manual stream test does not publish to these entities.
- Home Assistant history may contain receipt times, numeric IDs and links
  to local devices. No raw message, zone name or user name is added to the
  event payload or diagnostics.

## Offline verification

A synthetic test sends a pair of identical messages for each of 17 armed
areas, one zone report and each of 17 disarmed areas. Both status reads
show disarmed. The general panel entity ends with a disarm, the two alarm
entities retain the single report, and the other zone stays unknown.
The expected totals are 35 accepted reports and 35 suppressed duplicates.
