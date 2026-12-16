from __future__ import annotations

import math
from collections.abc import Iterable

_SUBDIVISIONS = 16
_MIN_LOG2 = -12  # 2^-12 ms ~= 0.00024 ms lower bound


def bucket_index(ms: float) -> int:
    if ms <= 0:
        return 0
    return max(0, int(math.floor((math.log2(ms) - _MIN_LOG2) * _SUBDIVISIONS)))


def bucket_midpoint(index: int) -> float:
    return float(2 ** (((index + 0.5) / _SUBDIVISIONS) + _MIN_LOG2))


class Histogram:
    """Mergeable log-bucket latency histogram (about 2.2% max relative bucket error)."""

    def __init__(self, buckets: dict[int, int] | None = None) -> None:
        self.buckets: dict[int, int] = dict(buckets or {})

    def add(self, ms: float, count: int = 1) -> None:
        idx = bucket_index(max(0.0, float(ms)))
        self.buckets[idx] = self.buckets.get(idx, 0) + count

    def merge_counts(self, other: dict[str, int] | dict[int, int]) -> None:
        for raw_idx, count in other.items():
            idx = int(raw_idx)
            if count > 0:
                self.buckets[idx] = self.buckets.get(idx, 0) + int(count)

    @classmethod
    def merge(cls, histograms: Iterable[dict[str, int] | dict[int, int] | Histogram]) -> Histogram:
        merged = cls()
        for item in histograms:
            if isinstance(item, Histogram):
                merged.merge_counts(item.buckets)
            else:
                merged.merge_counts(item)
        return merged

    def to_dict(self) -> dict[str, int]:
        return {str(k): v for k, v in sorted(self.buckets.items()) if v > 0}

    def total(self) -> int:
        return sum(self.buckets.values())

    def percentile(self, p: float) -> float:
        total = self.total()
        if total == 0:
            return 0.0
        target = max(1, math.ceil((p / 100.0) * total))
        cumulative = 0
        for idx in sorted(self.buckets):
            cumulative += self.buckets[idx]
            if cumulative >= target:
                return round(bucket_midpoint(idx), 3)
        return round(bucket_midpoint(max(self.buckets)), 3)

    def percentiles(self) -> dict[str, float]:
        return {f"p{p}_ms": self.percentile(p) for p in (50, 90, 95, 99)}

    def fraction_at_or_below(self, ms: float) -> float:
        total = self.total()
        if total == 0:
            return 0.0
        cutoff = bucket_index(ms)
        # Include buckets whose midpoint is <= ms.
        count = 0
        for idx, n in self.buckets.items():
            if bucket_midpoint(idx) <= ms * 1.022 or idx <= cutoff:
                count += n
        return count / total
