# Alpha 14 · Home Assistant and hikaxpro 3.0.0b1

This preview requires the Python client `hikaxpro==3.0.0b1`. Its version is
pinned in the integration manifest and the offline test requirements. Keep
the existing Home Assistant config entries and their entity IDs. No registry
migration or panel configuration change is needed for this step.

## Login and recovery

Setup signs in before reading the panel identity. A successful response
continues with the same device, zone, output and capability discovery.
The client handles session renewal. The integration does not repeat the
login when renewal fails within a refresh.

| Reported condition | What to expect |
| --- | --- |
| Wrong credentials | HA prompts for new credentials for the affected entry. |
| Account temporarily locked | Wait for the account to unlock before submitting the form. Opening the form makes no login request. |
| Timeout or transport failure | Setup retries later. A failed required refresh marks the entry unavailable until recovery. |
| Expired session after renewal | The current read fails. No extra sign-in loop runs in HA. |
| Permission denied or required operation unsupported | Check the account role or firmware support. A rejected optional status read affects only that section. |
| Malformed data | Required setup reads can retry. A failed required refresh cannot overwrite the previous snapshot. |

The reauthentication form changes only the username and password. It reloads
the original entry after successful validation. Another panel with the same
display name keeps its own credentials, services and event listener.
The diagnostic download keeps the existing anonymous counters. Client timeouts
and transport errors use the respective `timeout` and `transport` categories.

## Requests and live events

The coordinator uses client methods for device information, configuration,
capabilities, output status, batteries and standalone AC. A normal refresh
still reads areas, zones, peripherals, host and batteries. It reads AC
separately only if host power is missing or unusable. Setup requests and
the client's HTTP session renewal are outside these five or six logical
reads. No history, output search or additional capability query runs on a timer.

Live event settings, duplicate filtering, zone events and grouped area
notifications remain in place. A restart briefly interrupts the live stream.
Reports sent during that gap cannot be recovered from the stream.

## Verification

Run `python -B -m tools.check_offline` with the pinned test dependencies.
The V3 transport test runs the real client against synthetic responses. It
checks setup, five and six reads, account refusal at every stage, optional
permission errors, connection recovery and the absence of partial results.
Reauthentication tests verify that opening a form never tries the stored
password and that failed submissions leave the entry unchanged.

For a local installation, check the stream status and communication sensors
after a restart and at least one regular refresh. Keep disabled entries
disabled. Test rejected credentials and account lockouts only with synthetic
responses. To return to Alpha 13, restore that integration version alongside
`hikaxpro==2.3.1` and restart HA.
