"""Bounded per-entry communication statistics computed only from accepted polls."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .host_diagnostics import AC_SOURCE_STATUSES
from .poll_comparison import (
    BATTERY_DIFFERENCES, COMPARISON_DIFFERENT, COMPARISON_LABELS, COMPARISON_MATCH,
)
from .poll_errors import ERROR_KINDS
from .poll_evidence import EVIDENCE_SECTIONS, matched_change_fields
from .refresh import READ_SECTIONS, StatusSnapshot

AC_SOURCES: tuple[str, ...] = ("direct", "host")


class PollStatistics:
    """In-memory bounded aggregates for one config entry's status refreshes.

    Retains only integer counters and running sums over fixed allowlisted keys.
    Never stores raw payloads, per-poll history, power states or error details.
    """

    __slots__ = (
        "_successes",
        "_failures",
        "_duration_ms_total",
        "_duration_samples",
        "_read_ms_totals",
        "_read_ms_counts",
        "_comparison_counts",
        "_ac_source_counts",
        "_failed_reads",
        "_optional_errors",
        "_matched_changes",
        "_matched_fields",
        "_battery_differences",
        "_battery_rematches",
        "_has_previous",
    )

    def __init__(self) -> None:
        self._successes: int = 0
        self._failures: int = 0
        self._failed_reads: dict[str, dict[str, int]] = {}
        self._optional_errors: dict[str, dict[str, int]] = {}
        self._battery_differences = dict.fromkeys(BATTERY_DIFFERENCES, 0)
        self._battery_rematches = 0
        self._matched_fields: dict[str, dict[str, int]] = {key: {} for key in EVIDENCE_SECTIONS}
        self._matched_changes = dict.fromkeys(EVIDENCE_SECTIONS, 0)
        self._has_previous = False
        self._duration_ms_total: int = 0
        self._duration_samples: int = 0
        self._read_ms_totals: dict[str, int] = dict.fromkeys(READ_SECTIONS, 0)
        self._read_ms_counts: dict[str, int] = dict.fromkeys(READ_SECTIONS, 0)
        self._comparison_counts: dict[str, dict[str, int]] = {
            category: dict.fromkeys(labels, 0)
            for category, labels in COMPARISON_LABELS.items()
        }
        self._ac_source_counts: dict[str, dict[str, int]] = {
            source: dict.fromkeys(AC_SOURCE_STATUSES, 0)
            for source in AC_SOURCES
        }

    @property
    def successes(self) -> int:
        return self._successes

    @property
    def failures(self) -> int:
        return self._failures

    def record_success(
        self, result: StatusSnapshot, previous_host: dict | None = None,
        previous_comparison: dict[str, str] | None = None,
    ) -> None:
        """Record one accepted status snapshot."""
        if self._has_previous:
            changes = matched_change_fields(
                previous_host, previous_comparison, result.host_status, result.poll_comparison
            )
            for section, fields in changes.items():
                self._matched_changes[section] += 1
                counts = self._matched_fields[section]
                for field in fields:
                    counts[field] = counts.get(field, 0) + 1
        if isinstance(result.poll_comparison, Mapping):
            outcome = result.poll_comparison.get("hub_batteries")
            if outcome == COMPARISON_DIFFERENT:
                for category in self._battery_differences.keys() & result.battery_differences:
                    self._battery_differences[category] += 1
            elif (
                outcome == COMPARISON_MATCH and self._has_previous
                and previous_comparison is not None
                and previous_comparison.get("hub_batteries") == COMPARISON_DIFFERENT
            ):
                self._battery_rematches += 1
        self._has_previous = True
        for section, kind in result.optional_errors.items():
            if section in ("host", "ac_power", "hub_batteries"):
                _count_error(self._optional_errors, section, kind)
        self._successes += 1
        if type(result.duration_ms) is int and result.duration_ms >= 0:
            self._duration_ms_total += result.duration_ms
            self._duration_samples += 1
        if isinstance(result.read_ms, Mapping):
            for section in READ_SECTIONS:
                elapsed = result.read_ms.get(section)
                if type(elapsed) is int and elapsed >= 0:
                    self._read_ms_totals[section] += elapsed
                    self._read_ms_counts[section] += 1
        if isinstance(result.poll_comparison, Mapping):
            for category, counts in self._comparison_counts.items():
                outcome = result.poll_comparison.get(category)
                if isinstance(outcome, str) and outcome in counts:
                    counts[outcome] += 1
        if isinstance(result.ac_sources, Mapping):
            for source, counts in self._ac_source_counts.items():
                label = result.ac_sources.get(source)
                if isinstance(label, str) and label in counts:
                    counts[label] += 1

    def record_failure(self, section: str = "refresh", kind: str = "other") -> None:
        """Record one failed status refresh without altering success aggregates."""
        self._has_previous = False
        _count_error(self._failed_reads, section, kind)
        self._failures += 1

    def snapshot(self) -> dict[str, Any]:
        """Return a fresh, allowlisted copy safe for diagnostics export."""
        avg_duration_ms: float | None = None
        if self._duration_samples > 0:
            avg_duration_ms = round(
                self._duration_ms_total / self._duration_samples, 2
            )
        avg_read_ms = {
            section: round(self._read_ms_totals[section] / count, 2)
            for section in READ_SECTIONS
            if (count := self._read_ms_counts[section]) > 0
        }
        return {
            "successes": self._successes,
            "failures": self._failures,
            "failed_reads": {key: dict(counts) for key, counts in self._failed_reads.items()},
            "optional_errors": {key: dict(counts) for key, counts in self._optional_errors.items()},
            "matched_changes": dict(self._matched_changes),
            "matched_change_fields": {
                section: dict(counts) for section, counts in self._matched_fields.items()
            },
            "battery_differences": dict(self._battery_differences),
            "battery_match_after_difference": self._battery_rematches,
            "avg_duration_ms": avg_duration_ms,
            "avg_read_ms": avg_read_ms,
            "poll_comparison": {
                category: dict(counts)
                for category, counts in self._comparison_counts.items()
            },
            "ac_sources": {
                source: dict(counts)
                for source, counts in self._ac_source_counts.items()
            },
        }


def _count_error(totals: dict[str, dict[str, int]], section: str, kind: str) -> None:
    """Only protocol labels can become diagnostic keys."""
    counts = totals.setdefault(section if section in READ_SECTIONS else "refresh", {})
    label = kind if kind in ERROR_KINDS else "other"
    counts[label] = counts.get(label, 0) + 1
