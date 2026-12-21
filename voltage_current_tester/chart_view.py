"""无 Tk 依赖的曲线视图抽样与缓存。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class ChartViewData:
    samples: tuple[object, ...]
    max_voltage: float
    max_current: float
    source_count: int


def select_chart_indices(samples: Sequence[object], max_points: int) -> list[int]:
    """按连续桶保留电流/电压局部极值，输出有序且不超过预算。"""
    count = len(samples)
    budget = max(2, int(max_points))
    if count <= budget:
        return list(range(count))
    interior_budget = budget - 2
    bucket_count = max(1, interior_budget // 2)
    chosen: set[int] = {0, count - 1}
    interior_count = count - 2
    for bucket in range(bucket_count):
        start = 1 + interior_count * bucket // bucket_count
        end = 1 + interior_count * (bucket + 1) // bucket_count
        if end <= start:
            continue
        indexes = range(start, end)
        min_i = min(indexes, key=lambda i: float(getattr(samples[i], "current_ua")))
        max_i = max(range(start, end), key=lambda i: float(getattr(samples[i], "current_ua")))
        chosen.add(min_i)
        chosen.add(max_i)
    ordered = sorted(chosen)
    if len(ordered) > budget:
        middle = ordered[1:-1]
        keep = budget - 2
        middle = [middle[i * len(middle) // keep] for i in range(keep)]
        ordered = [0, *middle, count - 1]
    return ordered


class ChartViewCache:
    def __init__(self, max_points: int = 1200) -> None:
        self.max_points = max(2, int(max_points))
        self._key: tuple[int, int, int] | None = None
        self._value: ChartViewData | None = None
        self.build_count = 0

    def clear(self) -> None:
        self._key = None
        self._value = None

    def get(self, samples: Sequence[object], *, data_version: int) -> ChartViewData:
        key = (id(samples), len(samples), int(data_version))
        if key == self._key and self._value is not None:
            return self._value
        indices = select_chart_indices(samples, self.max_points)
        selected = tuple(samples[i] for i in indices)
        if samples:
            max_voltage = max(float(getattr(sample, "voltage_v")) for sample in samples)
            max_current = max(float(getattr(sample, "current_ua")) for sample in samples)
        else:
            max_voltage = max_current = 0.0
        value = ChartViewData(selected, max_voltage, max_current, len(samples))
        self._key = key
        self._value = value
        self.build_count += 1
        return value
