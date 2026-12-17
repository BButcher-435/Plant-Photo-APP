"""Latency samples, percentiles and their report (stdout and JUnit properties)."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

# Spec FOG-1: cached feed and map reads within 500 ms, heatmap reads within 1500 ms.
FEED_AND_MAP_P95_MS: Final = 500.0
HEATMAP_P95_MS: Final = 1500.0


def percentile(sorted_values: list[float], fraction: float) -> float:
    """The nearest-rank percentile (``fraction`` in (0, 1]) of already sorted values."""
    assert sorted_values, "no samples"
    rank = max(1, math.ceil(fraction * len(sorted_values)))
    return sorted_values[rank - 1]


@dataclass(frozen=True, slots=True)
class Summary:
    """Latency statistics of one request kind, in milliseconds."""

    kind: str
    count: int
    p50_ms: float
    p95_ms: float
    max_ms: float


@dataclass(slots=True)
class LatencyLog:
    """Per request kind: the measured latencies (seconds) and the HTTP statuses."""

    latencies: dict[str, list[float]] = field(default_factory=dict)
    statuses: dict[str, list[int]] = field(default_factory=dict)

    def add(self, kind: str, seconds: float, status: int) -> None:
        self.latencies.setdefault(kind, []).append(seconds)
        self.statuses.setdefault(kind, []).append(status)

    def failures(self) -> dict[str, dict[int, int]]:
        """Non-200 answers per kind (status -> count); empty when everything succeeded."""
        found: dict[str, dict[int, int]] = {}
        for kind, statuses in self.statuses.items():
            for status in statuses:
                if status != 200:
                    counts = found.setdefault(kind, {})
                    counts[status] = counts.get(status, 0) + 1
        return found

    def summaries(self) -> list[Summary]:
        result = []
        for kind, values in self.latencies.items():
            ordered = sorted(values)
            result.append(
                Summary(
                    kind=kind,
                    count=len(ordered),
                    p50_ms=round(percentile(ordered, 0.50) * 1000, 2),
                    p95_ms=round(percentile(ordered, 0.95) * 1000, 2),
                    max_ms=round(ordered[-1] * 1000, 2),
                )
            )
        return result

    @property
    def total(self) -> int:
        return sum(len(values) for values in self.latencies.values())


def report(
    summaries: Iterable[Summary],
    record: Callable[[str, object], None],
    *,
    prefix: str,
    extra: Mapping[str, object] | None = None,
) -> str:
    """Record every statistic as a JUnit test-suite property ``<prefix>_<kind>_<stat>``
    (``record_testsuite_property``: per-test properties are dropped by the default
    ``xunit2`` report format) and return a printable table."""
    lines = [f"{prefix}: kind                count    p50 ms    p95 ms    max ms"]
    for summary in summaries:
        for stat, value in (
            ("count", summary.count),
            ("p50_ms", summary.p50_ms),
            ("p95_ms", summary.p95_ms),
            ("max_ms", summary.max_ms),
        ):
            record(f"{prefix}_{summary.kind}_{stat}", value)
        lines.append(
            f"{prefix}: {summary.kind:<18} {summary.count:>6} {summary.p50_ms:>9.1f} "
            f"{summary.p95_ms:>9.1f} {summary.max_ms:>9.1f}"
        )
    for name, measured in (extra or {}).items():
        record(f"{prefix}_{name}", measured)
        lines.append(f"{prefix}: {name} = {measured}")
    return "\n".join(lines)


def p95_limit_ms(kind: str) -> float:
    """The spec's p95 target of a request kind."""
    return HEATMAP_P95_MS if kind == "heatmap" else FEED_AND_MAP_P95_MS


def missed_targets(summaries: Iterable[Summary]) -> list[str]:
    """``"<kind>: p95 <x> ms > <target> ms"`` for every kind that misses its spec target."""
    return [
        f"{summary.kind}: p95 {summary.p95_ms} ms > {p95_limit_ms(summary.kind)} ms"
        for summary in summaries
        if summary.p95_ms > p95_limit_ms(summary.kind)
    ]
