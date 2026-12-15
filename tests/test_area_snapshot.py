"""Area and panel status from synthetic ISAPI snapshots."""
import pytest
from homeassistant.components.alarm_control_panel import AlarmControlPanelState as State

from custom_components.hikvision_axpro import _area_snapshot


def area(number=1, mode="disarm", **fields):
    return {"SubSys": {"id": number, "arming": mode, "alarm": False, **fields}}


@pytest.mark.parametrize("payload", [
    None, {}, [], {"SubSysList": []}, {"SubSysList": "invalid"},
    {"SubSysList": [None]}, {"SubSysList": [area(enabled=False)]},
    {"SubSysList": [area(mode="unexpected")]}, {"SubSysList": [area(mode=None)]},
    {"SubSysList": [area(), {}]}, {"SubSysList": [area(), area()]},
])
def test_incomplete_status_is_never_an_explicit_disarm(payload):
    assert _area_snapshot(payload, False)[1] is None


@pytest.mark.parametrize(("mode", "expected"), [
    ("stay", State.ARMED_HOME), ("away", State.ARMED_AWAY),
    ("vacation", State.ARMED_VACATION), ("arming", State.ARMING),
    ("disarm", State.DISARMED),
])
def test_explicit_mode_on_area_zero(mode, expected):
    areas, status = _area_snapshot({"SubSysList": [area(0, mode)]}, False)
    assert status == expected
    assert list(areas) == [0]


def test_area_one_policy_and_trigger_override():
    payload = {"SubSysList": [area(2, "away")]}
    assert _area_snapshot(payload, True)[1] is None
    payload["SubSysList"].append(area())
    assert _area_snapshot(payload, True)[1] == State.DISARMED
    assert _area_snapshot(payload, False)[1] == State.ARMED_AWAY
    payload["SubSysList"].extend([None, area(3, alarm=True), area(4, enabled=False)])
    areas, status = _area_snapshot(payload, True)
    assert set(areas) == {1, 2, 3}
    assert status == State.TRIGGERED


def test_duplicate_ids_cannot_overwrite_an_alarm():
    payload = {"SubSysList": [area(alarm=True), area()]}
    areas, status = _area_snapshot(payload, False)
    assert areas == {}
    assert status == State.TRIGGERED
