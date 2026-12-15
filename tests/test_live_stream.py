"""Offline unit tests for the continuous AX Pro live_stream loop."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.hikvision_axpro import live_stream
from custom_components.hikvision_axpro.event import HikPanelEvent
from custom_components.hikvision_axpro.live_stream import (
    BACKOFF_SECONDS,
    COORDINATOR_PAUSE_SECONDS,
    DEDUP_WINDOW_SECONDS,
    DETAIL_COUNT_KEYS,
    EVENT_ARM_AND_DISARM,
    EVENT_TYPES,
    EVENT_ZONE_ALARM_TAMPER,
    HEALTHY_MIN_SECONDS,
    HEALTHY_RECONNECT_SECONDS,
    LiveStream,
    MAX_DEDUP_ENTRIES,
    STATUSES,
)
from custom_components.hikvision_axpro.stream_probe import COUNT_KEYS, OUTCOMES


@dataclass(frozen=True, slots=True)
class _Details:
    zone_id: Any = None
    area_id: Any = None
    direction: Any = None
    arming_mode: Any = None


def _zone_row(zone_id: Any, name: str = "Secret Zone Name") -> SimpleNamespace:
    return SimpleNamespace(zone=SimpleNamespace(id=zone_id, name=name))


class _StrictClient:
    """Client double that fails if LiveStream calls or mutates it."""

    def __init__(self) -> None:
        object.__setattr__(self, "host", "192.0.2.10")
        object.__setattr__(self, "_cookie", "WebSession=canary-cookie-never-leak")
        object.__setattr__(self, "user_level", 1)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AssertionError(f"LiveStream must not mutate client.{name}")

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"LiveStream must not access or call client.{name}")


class _StrictCoordinator:
    """Coordinator double allowing only reads of axpro, status and inventory."""

    def __init__(
        self,
        *,
        last_update_success: bool = True,
        zones: Any = None,
        zone_status: Any = None,
        sub_systems: Any = None,
    ) -> None:
        object.__setattr__(self, "axpro", _StrictClient())
        object.__setattr__(self, "last_update_success", last_update_success)
        if zones is not None:
            object.__setattr__(self, "zones", zones)
        if zone_status is not None:
            object.__setattr__(self, "zone_status", zone_status)
        if sub_systems is not None:
            object.__setattr__(self, "sub_systems", sub_systems)

    def set_last_update_success(self, value: bool) -> None:
        object.__setattr__(self, "last_update_success", value)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AssertionError(f"LiveStream must not mutate coordinator.{name}")

    def async_request_refresh(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("LiveStream must not trigger coordinator refresh")

    def async_add_listener(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("LiveStream must not register coordinator listeners")


class _FakeClock:
    """Deterministic fake monotonic clock and sleep harness with zero real waits."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now: float = start
        self.sleeps: list[float] = []
        self._sleep_hook: Any = None

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.now += delay
        if self._sleep_hook is not None:
            result = self._sleep_hook(delay)
            if asyncio.iscoroutine(result):
                await result
        await asyncio.sleep(0)


@contextmanager
def _patched_runtime(clock: _FakeClock, observe_impl: Any):
    with (
        patch.object(live_stream, "monotonic", side_effect=clock.monotonic),
        patch.object(live_stream, "sleep", side_effect=clock.sleep),
        patch.object(live_stream, "observe_stream", side_effect=observe_impl) as mock_obs,
    ):
        yield mock_obs


def _digest(tag: int) -> bytes:
    return bytes([(tag + i) & 0xFF for i in range(16)])


def test_exports_initial_state_and_no_logging() -> None:
    assert "logging" not in vars(live_stream)
    assert STATUSES == (
        "connecting",
        "listening",
        "retrying",
        "auth_required",
        "unsupported",
        "stopped",
    )
    assert LiveStream.statuses == STATUSES
    assert EVENT_TYPES == ("zone_alarm_tamper", "arm_and_disarm")
    assert LiveStream.event_types == EVENT_TYPES
    assert BACKOFF_SECONDS == (15.0, 30.0, 60.0, 120.0, 240.0, 300.0)
    assert HEALTHY_MIN_SECONDS == 60.0
    assert HEALTHY_RECONNECT_SECONDS == 2.0
    assert COORDINATOR_PAUSE_SECONDS == 30.0
    assert DEDUP_WINDOW_SECONDS == 0.25

    coord = _StrictCoordinator()
    stream = LiveStream(coord)
    assert stream.status == "connecting"

    snap = stream.snapshot()
    assert type(snap) is dict
    assert snap == {
        "status": "connecting",
        "connections": 0,
        "reconnects": 0,
        "failures": 0,
        "duplicates": 0,
        "events": 0,
        "last_event": None,
        "last_outcome": None,
    }
    # Mutating returned snapshot must not affect internal state.
    snap["status"] = "mutated"
    snap["events"] = 999
    snap["extra"] = "secret"
    assert stream.snapshot() == {
        "status": "connecting",
        "connections": 0,
        "reconnects": 0,
        "failures": 0,
        "duplicates": 0,
        "events": 0,
        "last_event": None,
        "last_outcome": None,
    }
    assert DETAIL_COUNT_KEYS == (
        "zone_matched",
        "zone_unresolved",
        "arm",
        "disarm",
        "direction_unknown",
    )
    counts = stream.detail_counts()
    assert type(counts) is dict
    assert counts == {
        "zone_matched": 0,
        "zone_unresolved": 0,
        "arm": 0,
        "disarm": 0,
        "direction_unknown": 0,
    }
    counts["zone_matched"] = 99
    counts["zone_id"] = 1
    assert stream.detail_counts() == {
        "zone_matched": 0,
        "zone_unresolved": 0,
        "arm": 0,
        "disarm": 0,
        "direction_unknown": 0,
    }


def test_transport_args_single_connection_and_no_heartbeat_notifications() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)
        status_snaps: list[dict[str, Any]] = []
        events_seen: list[str] = []
        stream.listen(lambda: status_snaps.append(stream.snapshot()))
        stream.listen_event(lambda event, details: events_seen.append(event))

        active_conns = 0
        max_active = 0
        seen_counts_ids: list[int] = []

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal active_conns, max_active
            active_conns += 1
            max_active = max(max_active, active_conns)
            try:
                assert client is coord.axpro
                assert extended is True
                assert counts == dict.fromkeys(COUNT_KEYS, 0)
                seen_counts_ids.append(id(counts))

                # Concurrent run() while active must be rejected.
                with pytest.raises(RuntimeError):
                    await stream.run()

                on_open()
                # Duplicate on_open on same connection must be ignored.
                on_open()
                assert stream.status == "listening"
                open_notifications = len(status_snaps)

                # Heartbeats / inactive CIDs update counts only and NEVER fire listeners.
                for _ in range(50):
                    counts["cid_inactive"] += 1
                    counts["heartbeat_videoloss_inactive"] += 1
                    clock.advance(2.0)

                assert len(status_snaps) == open_notifications
                assert events_seen == []

                if len(seen_counts_ids) == 1:
                    return "time_limit"
                return "auth_required"
            finally:
                active_conns -= 1

        with _patched_runtime(clock, fake_observe) as mock_obs:
            await stream.run()

        assert max_active == 1
        assert mock_obs.await_count == 2
        assert seen_counts_ids[0] != seen_counts_ids[1]
        assert clock.sleeps == [HEALTHY_RECONNECT_SECONDS]
        assert stream.snapshot() == {
            "status": "auth_required",
            "connections": 2,
            "reconnects": 1,
            "failures": 1,
            "duplicates": 0,
            "events": 0,
            "last_event": None,
            "last_outcome": "auth_required",
        }
        assert [s["status"] for s in status_snaps] == [
            "listening",   # connection 1 opened
            "connecting",  # healthy time_limit -> waiting 2s
            "listening",   # connection 2 opened (reconnect #1)
            "auth_required",
        ]

    asyncio.run(scenario())


def test_live_events_publish_immediately_and_ignore_invalid_inputs() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)

        received: list[str] = []
        stat_updates: list[dict[str, Any]] = []
        unsub_event = stream.listen_event(lambda event, details: received.append(event))
        unsub_stat = stream.listen(lambda: stat_updates.append(stream.snapshot()))

        saved_callbacks: list[Any] = []

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            saved_callbacks.append((on_open, on_live))
            on_open()
            assert stream.status == "listening"

            # Valid events publish immediately before observe_stream returns.
            on_live("cid_zone_alarm_tamper", _digest(1))
            assert received == [EVENT_ZONE_ALARM_TAMPER]
            assert stream.snapshot()["events"] == 1
            assert stream.snapshot()["last_event"] == EVENT_ZONE_ALARM_TAMPER

            on_live("cid_arm_and_disarm", _digest(2))
            assert received == [EVENT_ZONE_ALARM_TAMPER, EVENT_ARM_AND_DISARM]
            assert stream.snapshot()["events"] == 2
            assert stream.snapshot()["last_event"] == EVENT_ARM_AND_DISARM

            # Disallowed keys or invalid digests must be ignored completely.
            before_stats = len(stat_updates)
            on_live("cid_inactive", _digest(3))
            on_live("cid_active_other", _digest(4))
            on_live("raw-secret-event", _digest(5))
            on_live("cid_zone_alarm_tamper", b"short")
            on_live("cid_zone_alarm_tamper", b"x" * 17)
            on_live("cid_zone_alarm_tamper", "not-bytes-secret")  # type: ignore[arg-type]
            assert len(stat_updates) == before_stats
            assert received == [EVENT_ZONE_ALARM_TAMPER, EVENT_ARM_AND_DISARM]

            # Unsubscribe stops further delivery and is idempotent.
            unsub_event()
            unsub_event()
            unsub_stat()
            unsub_stat()

            on_live("cid_zone_alarm_tamper", _digest(6))
            assert received == [EVENT_ZONE_ALARM_TAMPER, EVENT_ARM_AND_DISARM]
            assert stream.snapshot()["events"] == 3
            return "unsupported"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        # Stray late callbacks after connection close must be ignored.
        late_open, late_live = saved_callbacks[0]
        late_open()
        late_live("cid_zone_alarm_tamper", _digest(99))

        snap = stream.snapshot()
        assert snap == {
            "status": "unsupported",
            "connections": 1,
            "reconnects": 0,
            "failures": 1,
            "duplicates": 0,
            "events": 3,
            "last_event": EVENT_ZONE_ALARM_TAMPER,
            "last_outcome": "unsupported",
        }
        assert "raw-secret" not in json.dumps(snap)
        assert "not-bytes-secret" not in json.dumps(snap)

    asyncio.run(scenario())


def test_dedup_within_250ms_of_first_per_connection_bounded_and_no_digest_retention() -> None:
    async def scenario() -> None:
        clock = _FakeClock(start=500.0)
        coord = _StrictCoordinator()
        stream = LiveStream(coord)
        published: list[str] = []
        stat_notifies = 0
        stream.listen_event(lambda event, details: published.append(event))
        stream.listen(lambda: None)

        def on_stat() -> None:
            nonlocal stat_notifies
            stat_notifies += 1

        stream.listen(on_stat)

        d_a = b"SECRET_DIGEST_A!"
        d_b = b"SECRET_DIGEST_B!"
        assert len(d_a) == 16 and len(d_b) == 16
        attempt = 0

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal attempt
            attempt += 1
            on_open()

            if attempt == 1:
                # t = 500.000: first publish
                on_live("cid_zone_alarm_tamper", d_a)
                assert len(published) == 1

                # t = 500.000: immediate duplicate -> suppressed
                on_live("cid_zone_alarm_tamper", d_a)
                assert len(published) == 1
                assert stream.snapshot()["duplicates"] == 1

                # t = 500.150: still within 250ms of first -> suppressed (must NOT slide window)
                clock.advance(0.150)
                on_live("cid_zone_alarm_tamper", d_a)
                assert len(published) == 1
                assert stream.snapshot()["duplicates"] == 2

                # t = 500.250: exactly 250ms of first -> suppressed
                clock.advance(0.100)
                on_live("cid_zone_alarm_tamper", d_a)
                assert len(published) == 1
                assert stream.snapshot()["duplicates"] == 3

                # Same digest with DIFFERENT key within window -> NOT suppressed
                on_live("cid_arm_and_disarm", d_a)
                assert len(published) == 2
                assert published[-1] == EVENT_ARM_AND_DISARM

                # Same key with DIFFERENT digest within window -> NOT suppressed
                on_live("cid_zone_alarm_tamper", d_b)
                assert len(published) == 3

                # t = 500.251: past 250ms of FIRST (500.000), even though 1ms after suppressed dup -> published!
                clock.advance(0.001)
                on_live("cid_zone_alarm_tamper", d_a)
                assert len(published) == 4
                assert stream.snapshot()["duplicates"] == 3

                # t = 500.400: within 250ms of second publish (500.251) -> suppressed
                clock.advance(0.149)
                on_live("cid_zone_alarm_tamper", d_a)
                assert len(published) == 4
                assert stream.snapshot()["duplicates"] == 4

                # Bounded cache check: flood MAX_DEDUP_ENTRIES + 20 unique digests within 250ms.
                clock.advance(1.0)
                base_published = len(published)
                base_dups = stream.snapshot()["duplicates"]
                flood = [bytes([i & 0xFF, (i >> 8) & 0xFF]) + b"Z" * 14 for i in range(MAX_DEDUP_ENTRIES + 20)]
                for dig in flood:
                    on_live("cid_zone_alarm_tamper", dig)
                assert len(published) == base_published + len(flood)

                # Newest digest is still in cache -> suppressed.
                on_live("cid_zone_alarm_tamper", flood[-1])
                assert stream.snapshot()["duplicates"] == base_dups + 1

                # Oldest digest was evicted due to cap -> re-publishes instead of growing unbounded.
                on_live("cid_zone_alarm_tamper", flood[0])
                assert len(published) == base_published + len(flood) + 1

                # End connection early (< 60s) so backoff runs, but we'll force clock < 250ms on next conn
                # to prove per-connection cache reset even if same digest arrives on connection 2.
                return "complete"

            # Attempt 2: same (key, d_a) must NOT be suppressed across connections.
            before = len(published)
            on_live("cid_zone_alarm_tamper", d_a)
            assert len(published) == before + 1
            return "auth_required"

        # Use custom sleep that does NOT advance clock so attempt 2 runs at same timestamp.
        async def zero_clock_sleep(delay: float) -> None:
            clock.sleeps.append(delay)
            await asyncio.sleep(0)

        with (
            patch.object(live_stream, "monotonic", side_effect=clock.monotonic),
            patch.object(live_stream, "sleep", side_effect=zero_clock_sleep),
            patch.object(live_stream, "observe_stream", side_effect=fake_observe),
        ):
            await stream.run()

        # Digests must never be persisted or exposed in snapshot or object state.
        snap = stream.snapshot()
        assert b"SECRET_DIGEST_A!" not in repr(vars(stream)).encode()
        assert b"SECRET_DIGEST_B!" not in repr(vars(stream)).encode()
        assert "SECRET_DIGEST" not in json.dumps(snap)
        assert stat_notifies > 0

    asyncio.run(scenario())


@pytest.mark.parametrize("healthy_outcome", ["complete", "time_limit", "part_limit"])
def test_healthy_reconnect_waits_2s_and_resets_backoff(healthy_outcome: str) -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)
        step = 0

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal step
            step += 1
            if step == 1:
                # Fail first -> 15s backoff
                return "connection_error"
            if step == 2:
                # Fail second -> 30s backoff
                return "timeout"
            if step == 3:
                # Healthy session: 10s connect delay, then >=60s open with useful traffic.
                clock.advance(10.0)
                on_open()
                counts["cid_inactive"] = 1
                clock.advance(HEALTHY_MIN_SECONDS)
                return healthy_outcome
            if step == 4:
                # Subsequent failure must start back at 15s because healthy cycle reset backoff.
                return "http_error"
            return "auth_required"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert clock.sleeps == [15.0, 30.0, HEALTHY_RECONNECT_SECONDS, 15.0]
        assert stream.snapshot() == {
            "status": "auth_required",
            "connections": 1,
            "reconnects": 0,
            "failures": 4,  # steps 1, 2, 4, 5 (NOT step 3!)
            "duplicates": 0,
            "events": 0,
            "last_event": None,
            "last_outcome": "auth_required",
        }

    asyncio.run(scenario())


def test_exponential_backoff_cap_and_no_reset_on_open_alone() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)

        # Every single one of these attempts MUST trigger exponential backoff
        # 15, 30, 60, 120, 240, 300, 300 — even when on_open() succeeds!
        scenarios = [
            # 1: Early EOF (complete after 59.9s with traffic) -> 15s
            ("open_early_complete", True, 59.9, {"cid_inactive": 5}, "complete"),
            # 2: Connect took 10s + open lasted 55s (<60s since open!) -> 30s
            ("open_slow_connect_short_stream", True, 55.0, {"cid_inactive": 5}, "time_limit"),
            # 3: Empty stream (900s open, 0 parsed messages) -> 60s
            ("open_empty", True, 900.0, {}, "time_limit"),
            # 4: Polluted non-int / unknown counts only -> treated as empty -> 120s
            ("open_polluted_counts", True, 900.0, {"cid_inactive": "raw", "bogus": 5}, "complete"),
            # 5: size_limit even after >=60s with traffic -> 240s
            ("open_size_limit", True, 300.0, {"cid_inactive": 50}, "size_limit"),
            # 6: timeout even after >=60s with traffic -> 300s (cap)
            ("open_timeout", True, 120.0, {"cid_inactive": 20}, "timeout"),
            # 7: early part_limit (<60s) -> 300s (stays capped)
            ("open_early_part_limit", True, 10.0, {"cid_inactive": 1024}, "part_limit"),
            # 8: complete without on_open -> 300s (stays capped)
            ("unopened_complete", False, 90.0, {"cid_inactive": 1}, "complete"),
            # 9: unexpected exception with secret message -> connection_error, 300s
            ("exception", True, 5.0, {}, RuntimeError("secret-exception-body")),
        ]
        idx = 0

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal idx
            if idx >= len(scenarios):
                return "unsupported"
            name, do_open, duration, extra_counts, outcome = scenarios[idx]
            idx += 1
            if name == "open_slow_connect_short_stream":
                clock.advance(10.0)
            if do_open:
                on_open()
            counts.update(extra_counts)
            clock.advance(duration)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert clock.sleeps == [15.0, 30.0, 60.0, 120.0, 240.0, 300.0, 300.0, 300.0, 300.0]
        snap = stream.snapshot()
        assert snap["status"] == "unsupported"
        assert snap["connections"] == 8  # all except unopened_complete and final unsupported
        assert snap["reconnects"] == 7
        assert snap["failures"] == len(scenarios) + 1
        assert snap["last_outcome"] == "unsupported"
        assert "secret-exception-body" not in json.dumps(snap)

    asyncio.run(scenario())


def test_exception_sets_connection_error_without_leaking_text() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)
        snapshots: list[dict[str, Any]] = []
        stream.listen(lambda: snapshots.append(stream.snapshot()))

        calls = 0

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ValueError("http://192.0.2.10 WebSession=supersecret")
            return "auth_required"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert snapshots[0]["status"] == "retrying"
        assert snapshots[0]["last_outcome"] == "connection_error"
        assert snapshots[0]["failures"] == 1
        assert "supersecret" not in json.dumps(snapshots)
        assert "192.0.2.10" not in json.dumps(snapshots)

    asyncio.run(scenario())


def test_coordinator_unhealthy_pauses_30s_without_connecting_or_spamming() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator(last_update_success=False)
        stream = LiveStream(coord)
        statuses: list[str] = []
        stream.listen(lambda: statuses.append(stream.status))

        pause_count = 0

        def on_sleep(delay: float) -> None:
            nonlocal pause_count
            if delay == COORDINATOR_PAUSE_SECONDS:
                pause_count += 1
                if pause_count == 2:
                    coord.set_last_update_success(True)
                elif pause_count == 3:
                    coord.set_last_update_success(True)

        clock._sleep_hook = on_sleep
        calls = 0

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal calls
            assert coord.last_update_success is True
            calls += 1
            if calls == 1:
                on_open()
                on_live("cid_zone_alarm_tamper", _digest(7))
                clock.advance(60.0)
                # Polling turns unhealthy during this healthy stream!
                coord.set_last_update_success(False)
                return "time_limit"
            return "auth_required"

        with _patched_runtime(clock, fake_observe) as mock_obs:
            await stream.run()

        assert mock_obs.await_count == 2
        # Two 30s pauses at startup, then healthy end while coordinator unhealthy -> 30s pause directly (no 2s!).
        assert clock.sleeps == [30.0, 30.0, 30.0]
        assert statuses == [
            "retrying",       # initial pause (NOT spammed on 2nd 30s pause!)
            "connecting",     # coordinator recovered -> connecting
            "listening",      # attempt 1 opened
            "listening",      # live event published
            "retrying",       # healthy end while coordinator unhealthy -> 30s pause
            "connecting",     # coordinator recovered -> attempt 2
            "auth_required",  # terminal stop
        ]
        assert stream.snapshot()["failures"] == 1

    asyncio.run(scenario())


def test_coordinator_pause_preserves_backoff_level() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator(last_update_success=True)
        stream = LiveStream(coord)
        calls = 0

        def on_sleep(delay: float) -> None:
            if delay == 15.0:
                coord.set_last_update_success(False)
            elif delay == COORDINATOR_PAUSE_SECONDS:
                coord.set_last_update_success(True)

        clock._sleep_hook = on_sleep

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal calls
            calls += 1
            if calls in (1, 2):
                return "connection_error"
            return "auth_required"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert clock.sleeps == [15.0, 30.0, 30.0]
        assert stream.snapshot()["failures"] == 3

    asyncio.run(scenario())


def test_cancel_before_open_propagates_and_marks_stopped() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)
        statuses: list[str] = []
        stream.listen(lambda: statuses.append(stream.status))
        entered = asyncio.Event()

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            entered.set()
            await asyncio.Future()

        with _patched_runtime(clock, fake_observe):
            task = asyncio.create_task(stream.run())
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        assert stream.status == "stopped"
        assert statuses == ["stopped"]
        assert stream.snapshot()["connections"] == 0
        assert stream.snapshot()["failures"] == 0

    asyncio.run(scenario())


def test_post_open_invalid_empty_eof_retries_with_backoff() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)
        calls = 0

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal calls
            calls += 1
            if calls == 1:
                on_open()
                return "invalid"
            return "auth_required"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert calls == 2
        assert clock.sleeps == [15]
        assert stream.snapshot() == {
            "status": "auth_required",
            "connections": 1,
            "reconnects": 0,
            "failures": 2,
            "duplicates": 0,
            "events": 0,
            "last_event": None,
            "last_outcome": "auth_required",
        }

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("raw_outcome", "expected_status", "expected_outcome"),
    [
        ("auth_required", "auth_required", "auth_required"),
        ("unsupported", "unsupported", "unsupported"),
        ("invalid", "unsupported", "invalid"),
        ("secret-unrecognized-outcome", "unsupported", "invalid"),
    ],
)
def test_terminal_outcomes_stop_without_retry_and_persist_until_reload(
    raw_outcome: str,
    expected_status: str,
    expected_outcome: str,
) -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            return raw_outcome

        with _patched_runtime(clock, fake_observe) as mock_obs:
            await stream.run()
            # Calling run() again without reload must remain stopped with no reconnect.
            await stream.run()

        assert mock_obs.await_count == 1
        assert clock.sleeps == []
        snap = stream.snapshot()
        assert snap["status"] == expected_status
        assert snap["last_outcome"] == expected_outcome
        assert snap["last_outcome"] in OUTCOMES
        assert snap["failures"] == 1
        assert "secret-unrecognized-outcome" not in json.dumps(snap)

    asyncio.run(scenario())


def test_cancel_during_open_stream_propagates_and_closes_cleanly() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)
        statuses: list[str] = []
        stream.listen(lambda: statuses.append(stream.status))

        started = asyncio.Event()
        cleaned_up = False

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            nonlocal cleaned_up
            on_open()
            on_live("cid_arm_and_disarm", _digest(11))
            started.set()
            try:
                await asyncio.Future()
            finally:
                cleaned_up = True

        tasks_before = len(asyncio.all_tasks())
        with _patched_runtime(clock, fake_observe):
            task = asyncio.create_task(stream.run())
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        assert cleaned_up is True
        assert stream.status == "stopped"
        assert statuses == ["listening", "listening", "stopped"]
        assert stream.snapshot()["failures"] == 0
        assert stream.snapshot()["events"] == 1
        assert len(asyncio.all_tasks()) == tasks_before

    asyncio.run(scenario())


@pytest.mark.parametrize("wait_kind", ["backoff", "healthy_reconnect", "coordinator_pause"])
def test_cancel_during_wait_propagates_and_marks_stopped(wait_kind: str) -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator(last_update_success=(wait_kind != "coordinator_pause"))
        stream = LiveStream(coord)
        in_sleep = asyncio.Event()
        sleep_delays: list[float] = []

        async def blocking_sleep(delay: float) -> None:
            sleep_delays.append(delay)
            in_sleep.set()
            await asyncio.Future()

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            if wait_kind == "healthy_reconnect":
                on_open()
                counts["cid_inactive"] = 1
                clock.advance(HEALTHY_MIN_SECONDS)
                return "time_limit"
            return "connection_error"

        with (
            patch.object(live_stream, "monotonic", side_effect=clock.monotonic),
            patch.object(live_stream, "sleep", side_effect=blocking_sleep),
            patch.object(live_stream, "observe_stream", side_effect=fake_observe),
        ):
            task = asyncio.create_task(stream.run())
            await in_sleep.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        expected_delay = {
            "backoff": 15.0,
            "healthy_reconnect": HEALTHY_RECONNECT_SECONDS,
            "coordinator_pause": COORDINATOR_PAUSE_SECONDS,
        }[wait_kind]
        assert sleep_delays == [expected_delay]
        assert stream.status == "stopped"

    asyncio.run(scenario())


def test_listener_unsubscribing_peer_during_dispatch_is_safe() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator()
        stream = LiveStream(coord)
        called: list[str] = []
        unsub_b: list[Any] = []

        def listener_a(event: str, details: dict[str, int | str]) -> None:
            called.append(f"a:{event}")
            if unsub_b:
                unsub_b[0]()

        def listener_b(event: str, details: dict[str, int | str]) -> None:
            called.append(f"b:{event}")

        stream.listen_event(listener_a)
        unsub_b.append(stream.listen_event(listener_b))

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            on_open()
            on_live("cid_zone_alarm_tamper", _digest(42))
            on_live("cid_arm_and_disarm", _digest(43))
            return "auth_required"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert "a:zone_alarm_tamper" in called
        assert "a:arm_and_disarm" in called
        assert "b:arm_and_disarm" not in called

    asyncio.run(scenario())


def test_zone_and_area_resolution_honors_zero_rejects_duplicates_bools_and_offsets() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator(
            zones={
                0: SimpleNamespace(id=0, name="Secret Zone Zero"),
                1: SimpleNamespace(id=1, name="Secret Zone One"),
                2: SimpleNamespace(id=2, name="Secret Dup Zone"),
                3: SimpleNamespace(id=3, name="Secret Missing In List"),
            },
            zone_status=SimpleNamespace(
                zone_list=[
                    _zone_row(0, "Secret Zone Zero"),
                    _zone_row(1, "Secret Zone One"),
                    _zone_row(2, "Secret Dup A"),
                    _zone_row(2, "Secret Dup B"),
                ]
            ),
            sub_systems={
                0: SimpleNamespace(id=0, name="Secret Area Zero"),
                1: SimpleNamespace(id=1, name="Secret Area One"),
            },
        )
        stream = LiveStream(coord)
        delivered: list[tuple[str, dict[str, int | str]]] = []
        stream.listen_event(lambda event, details: delivered.append((event, details)))

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            on_open()
            # Real int 0 for both zone_id and area_id; cross-category arm fields ignored.
            on_live(
                "cid_zone_alarm_tamper",
                _digest(1),
                _Details(zone_id=0, area_id=0, direction="arm", arming_mode="away"),
            )
            # Duplicate zone_id rows in zone_status.zone_list must be rejected; valid area_id kept.
            on_live("cid_zone_alarm_tamper", _digest(2), _Details(zone_id=2, area_id=1))
            # Present in coordinator.zones but absent from supplied zone_status.zone_list -> rejected.
            on_live("cid_zone_alarm_tamper", _digest(3), _Details(zone_id=3, area_id=99))
            # Unambiguous sibling zone still resolves even when another zone is duplicated.
            on_live("cid_zone_alarm_tamper", _digest(4), _Details(zone_id=1, area_id=1))
            # Reject bool, negative, str, float, missing.
            on_live("cid_zone_alarm_tamper", _digest(5), _Details(zone_id=True, area_id=False))
            on_live("cid_zone_alarm_tamper", _digest(6), _Details(zone_id=False, area_id=True))
            on_live("cid_zone_alarm_tamper", _digest(7), _Details(zone_id=-1, area_id=-1))
            on_live("cid_zone_alarm_tamper", _digest(8), _Details(zone_id="1", area_id="1"))
            on_live("cid_zone_alarm_tamper", _digest(9), _Details(zone_id=1.0, area_id=1.0))
            on_live("cid_zone_alarm_tamper", _digest(10), None)
            # Duplicate within 250ms must not re-deliver or increment detail_counts.
            on_live("cid_zone_alarm_tamper", _digest(1), _Details(zone_id=0, area_id=0))
            on_live("cid_zone_alarm_tamper", _digest(2), _Details(zone_id=2, area_id=1))
            return "auth_required"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert delivered == [
            (EVENT_ZONE_ALARM_TAMPER, {"area_id": 0, "zone_id": 0}),
            (EVENT_ZONE_ALARM_TAMPER, {"area_id": 1}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {"area_id": 1, "zone_id": 1}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
        ]
        # Verify exact int keys and no bool values slipped in.
        assert type(delivered[0][1]["zone_id"]) is int
        assert type(delivered[0][1]["area_id"]) is int
        assert stream.snapshot()["events"] == 10
        assert stream.snapshot()["duplicates"] == 2
        assert stream.detail_counts() == {
            "zone_matched": 2,
            "zone_unresolved": 8,
            "arm": 0,
            "disarm": 0,
            "direction_unknown": 0,
        }
        assert "Secret" not in json.dumps(delivered)
        assert "Secret" not in json.dumps(stream.detail_counts())
        assert "Secret" not in repr(vars(stream))

    asyncio.run(scenario())


def test_zone_matching_without_zone_status_and_bool_inventory_keys_rejected() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        # No zone_status supplied; bool keys in inventory must never match ints 0 or 1.
        coord = _StrictCoordinator(
            zones={True: object(), False: object(), 5: object()},
            sub_systems={True: object(), False: object(), 2: object()},
        )
        stream = LiveStream(coord)
        delivered: list[tuple[str, dict[str, int | str]]] = []
        stream.listen_event(lambda event, details: delivered.append((event, details)))

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            on_open()
            # Never offset: zone 4 or 6 must not match 5; bool keys must not match 0 or 1.
            on_live("cid_zone_alarm_tamper", _digest(1), _Details(zone_id=1, area_id=1))
            on_live("cid_zone_alarm_tamper", _digest(2), _Details(zone_id=0, area_id=0))
            on_live("cid_zone_alarm_tamper", _digest(3), _Details(zone_id=4, area_id=3))
            on_live("cid_zone_alarm_tamper", _digest(4), _Details(zone_id=5, area_id=2))
            return "auth_required"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert delivered == [
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ZONE_ALARM_TAMPER, {"area_id": 2, "zone_id": 5}),
        ]
        assert stream.detail_counts() == {
            "zone_matched": 1,
            "zone_unresolved": 3,
            "arm": 0,
            "disarm": 0,
            "direction_unknown": 0,
        }

    asyncio.run(scenario())


def test_arm_and_disarm_details_counts_and_unhealthy_inventory_gate() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator(
            zones={1: SimpleNamespace(id=1, name="Secret Zone")},
            zone_status=SimpleNamespace(zone_list=[_zone_row(1)]),
            sub_systems={0: SimpleNamespace(id=0), 1: SimpleNamespace(id=1)},
        )
        stream = LiveStream(coord)
        delivered: list[tuple[str, dict[str, int | str]]] = []

        # Mutating details in one listener must not affect another listener.
        def mutating_listener(event: str, details: dict[str, int | str]) -> None:
            details["mutated"] = "bad"

        stream.listen_event(mutating_listener)
        stream.listen_event(lambda event, details: delivered.append((event, details)))

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            on_open()
            # zone_id must never appear on arm_and_disarm even when present in inventory.
            on_live(
                "cid_arm_and_disarm",
                _digest(1),
                _Details(zone_id=1, area_id=1, direction="arm", arming_mode="away"),
            )
            on_live(
                "cid_arm_and_disarm",
                _digest(2),
                _Details(area_id=0, direction="arm", arming_mode="stay"),
            )
            on_live(
                "cid_arm_and_disarm",
                _digest(3),
                _Details(direction="arm", arming_mode="automatic"),
            )
            on_live(
                "cid_arm_and_disarm",
                _digest(4),
                _Details(direction="arm", arming_mode="invalid_mode"),
            )
            # Disarm with no mode and automatic disarm (CID 1403) both preserve valid fields.
            on_live(
                "cid_arm_and_disarm",
                _digest(5),
                _Details(area_id=1, direction="disarm", arming_mode=None),
            )
            on_live(
                "cid_arm_and_disarm",
                _digest(10),
                _Details(area_id=1, direction="disarm", arming_mode="automatic"),
            )
            # Unknown / invalid direction must drop arming_mode and count direction_unknown.
            on_live(
                "cid_arm_and_disarm",
                _digest(6),
                _Details(area_id=1, direction=None, arming_mode="away"),
            )
            on_live(
                "cid_arm_and_disarm",
                _digest(7),
                _Details(direction="armed", arming_mode="stay"),
            )
            # Mid-stream polling failure disables inventory lookups while keeping direction/mode.
            coord.set_last_update_success(False)
            on_live(
                "cid_zone_alarm_tamper",
                _digest(8),
                _Details(zone_id=1, area_id=1),
            )
            on_live(
                "cid_arm_and_disarm",
                _digest(9),
                _Details(area_id=1, direction="arm", arming_mode="stay"),
            )
            # Duplicates suppressed after dedup must not affect detail_counts.
            on_live(
                "cid_arm_and_disarm",
                _digest(9),
                _Details(area_id=1, direction="arm", arming_mode="stay"),
            )
            return "auth_required"

        with _patched_runtime(clock, fake_observe):
            await stream.run()

        assert delivered == [
            (EVENT_ARM_AND_DISARM, {"area_id": 1, "direction": "arm", "arming_mode": "away"}),
            (EVENT_ARM_AND_DISARM, {"area_id": 0, "direction": "arm", "arming_mode": "stay"}),
            (EVENT_ARM_AND_DISARM, {"direction": "arm", "arming_mode": "automatic"}),
            (EVENT_ARM_AND_DISARM, {"direction": "arm"}),
            (EVENT_ARM_AND_DISARM, {"area_id": 1, "direction": "disarm"}),
            (EVENT_ARM_AND_DISARM, {"area_id": 1, "direction": "disarm", "arming_mode": "automatic"}),
            (EVENT_ARM_AND_DISARM, {"area_id": 1}),
            (EVENT_ARM_AND_DISARM, {}),
            (EVENT_ZONE_ALARM_TAMPER, {}),
            (EVENT_ARM_AND_DISARM, {"direction": "arm", "arming_mode": "stay"}),
        ]
        assert stream.detail_counts() == {
            "zone_matched": 0,
            "zone_unresolved": 1,
            "arm": 5,
            "disarm": 2,
            "direction_unknown": 2,
        }
        # snapshot() must remain unchanged with its exact original keys.
        assert set(stream.snapshot()) == {
            "status",
            "connections",
            "reconnects",
            "failures",
            "duplicates",
            "events",
            "last_event",
            "last_outcome",
        }

    asyncio.run(scenario())


def test_panel_event_entity_delivers_metadata_without_stale_fields() -> None:
    async def scenario() -> None:
        clock = _FakeClock()
        coord = _StrictCoordinator(
            zones={0: SimpleNamespace(id=0, name="Secret Zone 0")},
            zone_status=SimpleNamespace(zone_list=[_zone_row(0, "Secret Zone 0")]),
            sub_systems={1: SimpleNamespace(id=1, name="Secret Area 1")},
        )
        object.__setattr__(coord, "device_name", "AX Pro")
        object.__setattr__(coord, "mac", "00:11:22:33:44:55")

        stream = LiveStream(coord)
        entity = HikPanelEvent(coord, "entry-1", stream)
        assert entity.unique_id == "entry-1-panel-event"
        assert entity.entity_id == "event.ax_pro_panel_event"
        assert entity.event_types == ["zone_alarm_tamper", "arm_and_disarm"]

        history: list[tuple[str | None, dict[str, Any]]] = []
        entity.async_write_ha_state = lambda: history.append(  # type: ignore[method-assign]
            (entity.state, dict(entity.state_attributes))
        )
        unsub = stream.listen_event(entity._receive)

        async def fake_observe(client, counts, *, extended, on_open, on_live):
            on_open()
            on_live(
                "cid_arm_and_disarm",
                _digest(1),
                _Details(zone_id=0, area_id=1, direction="arm", arming_mode="away"),
            )
            on_live(
                "cid_zone_alarm_tamper",
                _digest(2),
                _Details(zone_id=0, area_id=1),
            )
            # Duplicate suppressed -> no state write or sequence advance.
            on_live(
                "cid_zone_alarm_tamper",
                _digest(2),
                _Details(zone_id=0, area_id=1),
            )
            on_live(
                "cid_arm_and_disarm",
                _digest(3),
                _Details(area_id=1, direction="disarm"),
            )
            on_live("cid_arm_and_disarm", _digest(4), _Details())
            on_live("cid_zone_alarm_tamper", _digest(5), _Details(zone_id=99, area_id=99))
            return "auth_required"

        try:
            with _patched_runtime(clock, fake_observe):
                await stream.run()
        finally:
            unsub()

        assert len(history) == 5
        assert all(isinstance(ts, str) and ts for ts, _ in history)
        assert [attrs for _, attrs in history] == [
            {
                "event_type": "arm_and_disarm",
                "sequence": 1,
                "area_id": 1,
                "direction": "arm",
                "arming_mode": "away",
            },
            {
                "event_type": "zone_alarm_tamper",
                "sequence": 2,
                "area_id": 1,
                "zone_id": 0,
            },
            {
                "event_type": "arm_and_disarm",
                "sequence": 3,
                "area_id": 1,
                "direction": "disarm",
            },
            {
                "event_type": "arm_and_disarm",
                "sequence": 4,
            },
            {
                "event_type": "zone_alarm_tamper",
                "sequence": 5,
            },
        ]

        # Direct _receive call filters invalid/cross-category keys and protects sequence.
        entity._receive(
            EVENT_ZONE_ALARM_TAMPER,
            {
                "sequence": 999,
                "zone_id": True,  # type: ignore[dict-item]
                "area_id": -1,
                "direction": "arm",
                "arming_mode": "away",
                "name": "Secret",
            },
        )
        assert history[-1][1] == {"event_type": "zone_alarm_tamper", "sequence": 6}
        entity._receive(EVENT_ARM_AND_DISARM)
        assert history[-1][1] == {"event_type": "arm_and_disarm", "sequence": 7}

    asyncio.run(scenario())
