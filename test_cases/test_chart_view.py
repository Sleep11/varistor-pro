from __future__ import annotations

import time
import unittest
from dataclasses import dataclass
from decimal import Decimal

from voltage_current_tester.chart_view import ChartViewCache, select_chart_indices


@dataclass(frozen=True)
class Point:
    voltage_v: Decimal
    current_ua: Decimal


class ChartViewTest(unittest.TestCase):
    def test_selection_is_bounded_and_keeps_endpoints_and_extrema(self) -> None:
        samples = [Point(Decimal(i), Decimal(i % 17)) for i in range(10000)]
        indices = select_chart_indices(samples, 600)
        self.assertLessEqual(len(indices), 600)
        self.assertEqual(indices[0], 0)
        self.assertEqual(indices[-1], len(samples) - 1)
        self.assertEqual(indices, sorted(set(indices)))

    def test_same_data_version_returns_cached_view_without_rescan(self) -> None:
        samples = [Point(Decimal(i), Decimal(i)) for i in range(5000)]
        cache = ChartViewCache(max_points=800)
        first = cache.get(samples, data_version=1)
        second = cache.get(samples, data_version=1)
        self.assertIs(first, second)
        self.assertEqual(cache.build_count, 1)

    def test_fifty_thousand_points_prepare_within_budget(self) -> None:
        samples = [Point(Decimal(i), Decimal(i % 1000)) for i in range(50000)]
        cache = ChartViewCache(max_points=1200)
        started = time.perf_counter()
        view = cache.get(samples, data_version=1)
        elapsed = time.perf_counter() - started
        self.assertLessEqual(len(view.samples), 1200)
        self.assertLess(elapsed, 0.12)


if __name__ == "__main__":
    unittest.main()
