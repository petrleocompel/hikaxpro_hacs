"""Anonymous aggregate evidence from events and scheduled status samples."""

import json
from types import SimpleNamespace

from custom_components.hikvision_axpro.model import Status
from custom_components.hikvision_axpro.stream_summary import StreamSummary


def test_shape_and_timing_are_independent_and_bounded():
    summary = StreamSummary()
    assert summary.record_message("cid_inactive", frozenset(), 0)
    assert not summary.record_message(
        "cid_inactive", frozenset({"container", "uppercase", "secret-shape"}), 2000
    )
    flags = frozenset({"container", "type", "zone_alarm_tamper", "zone", "code", "code_1103"})
    assert summary.record_message("cid_zone_alarm_tamper", flags, 3000)
    assert not summary.record_message("cid_inactive", flags, 4300)
    assert not summary.record_message("secret-key", flags, 4800)
    assert not summary.record_message("cid_inactive", frozenset({"ambiguous"}), 6000)
    data = summary.snapshot()
    assert data["cid_fields"]["inactive"] == {
        "no_container": 1, "container": 2, "uppercase": 1, "no_type": 1,
        "type": 1, "zone_alarm_tamper": 1, "zone": 1, "code": 1, "code_1103": 1, "ambiguous": 1,
    }
    assert data["cid_fields"]["active"] == dict.fromkeys(flags, 1)
    assert data["message_timing"]["cid_inactive"] == {
        "count": 4, "first_ms": 0, "last_ms": 6000,
        "min_gap_ms": 1700, "max_gap_ms": 2300, "mean_gap_ms": 2000,
    }
    assert data["message_timing"]["cid_zone_alarm_tamper"] == {
        "count": 1, "first_ms": 3000, "last_ms": 3000,
    }
    assert "secret" not in json.dumps(data)
    data["cid_fields"]["active"].clear()
    data["message_timing"].clear()
    assert summary.snapshot()["cid_fields"]["active"] == dict.fromkeys(flags, 1)
    assert len(summary.snapshot()["message_timing"]) == 2


def test_failed_samples_ignore_stale_flags_and_success_counts_once_per_kind():
    summary = StreamSummary()
    zone = SimpleNamespace(alarm=True, status=Status.TRIGGER, name="secret-zone")
    area = SimpleNamespace(alarm=True, name="secret-area")
    coordinator = SimpleNamespace(
        last_update_success=False, zones={0: zone, 1: zone}, sub_systems={0: area}
    )
    summary.record_poll(coordinator, 10)
    assert not summary.snapshot()["poll_samples"]["signals"]
    coordinator.last_update_success = True
    summary.record_poll(coordinator, 20)
    zone.alarm = 1
    zone.status = Status.ONLINE
    area.alarm = False
    summary.record_poll(coordinator, 30)
    polls = summary.snapshot()["poll_samples"]
    assert polls["successes"] == 2 and polls["failures"] == 1
    assert polls["signals"] == {
        kind: {"count": 1, "first_ms": 20, "last_ms": 20}
        for kind in ("area_alarm", "zone_alarm", "zone_trigger")
    }
    assert "secret-" not in json.dumps(polls)


def test_sample_1103_requires_all_fields_in_the_same_envelope():
    summary = StreamSummary()
    full = frozenset({"container", "zone_alarm_tamper", "code_1103", "zone", "system"})
    for flag in full:
        summary.record_message("cid_zone_alarm_tamper", full - {flag}, 0)
    assert not summary.snapshot()["sample_1103"]
    summary.record_message("cid_inactive", full, 310)
    summary.record_message("cid_zone_alarm_tamper", full, 500)
    summary.record_message("cid_zone_alarm_tamper", full, 1000)
    samples = summary.snapshot()["sample_1103"]
    assert samples["inactive"] == {"count": 1, "first_ms": 310, "last_ms": 310}
    assert samples["active"]["count"] == 2 and samples["active"]["mean_gap_ms"] == 500


def test_pir_subset_is_separate_from_cid_and_other_delivery_totals():
    summary = StreamSummary()
    summary.record_message("cid_inactive", frozenset({"pir"}), 0)
    summary.record_message("other_messages", frozenset(), 2)
    assert not summary.snapshot()["pir_messages"]
    summary.record_message("other_messages", frozenset({"pir"}), 12)
    result = summary.snapshot()
    assert result["pir_messages"] == {"count": 1, "first_ms": 12, "last_ms": 12}
    assert result["message_timing"]["other_messages"]["count"] == 2
