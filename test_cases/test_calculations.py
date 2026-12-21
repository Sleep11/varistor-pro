import unittest
from decimal import Decimal

from voltage_current_tester.calculations import (
    MeasurementPoint,
    calculate_i75,
    calculate_u1ma,
    calculate_v75,
    is_valid_point,
)


def p(voltage: str, current: str, out: int, v_status: str = "OK", i_status: str = "OK") -> MeasurementPoint:
    return MeasurementPoint(
        voltage_v=Decimal(voltage), current_ua=Decimal(current), out=out,
        v_status=v_status, i_status=i_status,
    )


class CalculationsTest(unittest.TestCase):
    """§10.2/§10.3:U1mA、V75、I75 的 Decimal 插值与有效点规则。"""

    def test_u1ma_document_example(self) -> None:
        points = [p("4900", "900", 490), p("5100", "1100", 510)]
        self.assertEqual(calculate_u1ma(points, Decimal("1000")), Decimal("5000"))

    def test_u1ma_exact_limit_uses_that_point(self) -> None:
        points = [p("4900", "900", 490), p("5000", "1000", 500)]
        self.assertEqual(calculate_u1ma(points, Decimal("1000")), Decimal("5000"))

    def test_first_point_at_or_above_limit_is_invalid(self) -> None:
        self.assertIsNone(calculate_u1ma([p("5000", "1000", 500)], Decimal("1000")))

    def test_limit_never_reached_returns_none(self) -> None:
        points = [p("4000", "500", 400), p("4500", "800", 450)]
        self.assertIsNone(calculate_u1ma(points, Decimal("1000")))

    def test_non_monotonic_voltage_is_invalid(self) -> None:
        points = [p("5000", "900", 490), p("4900", "1100", 510)]
        self.assertIsNone(calculate_u1ma(points, Decimal("1000")))

    def test_non_monotonic_out_is_invalid(self) -> None:
        points = [p("4900", "900", 510), p("5100", "1100", 490)]
        self.assertIsNone(calculate_u1ma(points, Decimal("1000")))

    def test_below_range_breaks_interpolation(self) -> None:
        points = [
            p("4900", "900", 490),
            p("4950", "950", 495, i_status="BELOW_RANGE"),
            p("5100", "1100", 510),
        ]
        self.assertIsNone(calculate_u1ma(points, Decimal("1000")))

    def test_invalid_v_status_breaks_interpolation(self) -> None:
        points = [
            p("4900", "900", 490),
            p("4950", "950", 495, v_status="FAULT"),
            p("5100", "1100", 510),
        ]
        self.assertIsNone(calculate_u1ma(points, Decimal("1000")))

    def test_duplicate_current_denominator_zero_is_invalid(self) -> None:
        points = [p("4900", "900", 490), p("5100", "900", 510)]
        self.assertIsNone(calculate_u1ma(points, Decimal("1000")))

    def test_v75_is_three_quarters(self) -> None:
        self.assertEqual(calculate_v75(Decimal("5000")), Decimal("3750"))

    def test_i75_document_example(self) -> None:
        points = [p("3700", "2", 370), p("3800", "4", 380)]
        self.assertEqual(calculate_i75(points, Decimal("3750")), Decimal("3"))

    def test_i75_no_bracketing_point_returns_none(self) -> None:
        points = [p("1000", "1", 100), p("2000", "2", 200)]
        self.assertIsNone(calculate_i75(points, Decimal("3750")))

    def test_i75_equal_adjacent_voltage_returns_none(self) -> None:
        points = [p("3750", "1", 100), p("3750", "2", 200)]
        self.assertIsNone(calculate_i75(points, Decimal("3750")))

    def test_i75_equal_adjacent_voltage_is_skipped_not_whole_segment_invalid(self) -> None:
        points = [
            p("3600", "1", 100),
            p("3600", "1.2", 110),
            p("3700", "2", 120),
            p("3800", "4", 130),
        ]
        self.assertEqual(calculate_i75(points, Decimal("3750")), Decimal("3"))

    def test_i75_reversed_curve_returns_none(self) -> None:
        points = [p("4000", "2", 200), p("3000", "1", 100)]
        self.assertIsNone(calculate_i75(points, Decimal("3750")))

    def test_i75_reversal_before_later_bracket_is_invalid(self) -> None:
        points = [
            p("3800", "4", 100),
            p("3700", "3", 110),
            p("3740", "3.2", 120),
            p("3760", "3.8", 130),
        ]
        self.assertIsNone(calculate_i75(points, Decimal("3750")))

    def test_negative_voltage_breaks_u1ma(self) -> None:
        points = [p("-10", "900", 490), p("5100", "1100", 510)]
        self.assertIsNone(calculate_u1ma(points, Decimal("1000")))
        self.assertFalse(is_valid_point(p("-1", "1", 1)))
        self.assertFalse(is_valid_point(p("100", "-1", 1)))
        self.assertIsNone(calculate_u1ma([p("4900", "-5", 490), p("5100", "1100", 510)], Decimal("1000")))
        self.assertIsNone(calculate_i75([p("3700", "-1", 370), p("3800", "4", 380)], Decimal("3750")))

    def test_i75_below_range_point_breaks(self) -> None:
        points = [
            p("3700", "2", 370),
            p("3740", "2", 374, i_status="BELOW_RANGE"),
            p("3800", "4", 380),
        ]
        self.assertIsNone(calculate_i75(points, Decimal("3750")))

    def test_decimal_arithmetic_is_exact(self) -> None:
        # 十进制运算不引入 float 误差
        points = [p("0.1", "0.1", 1), p("0.3", "0.3", 2)]
        self.assertEqual(calculate_u1ma(points, Decimal("0.2")), Decimal("0.2"))

    def test_is_valid_point(self) -> None:
        self.assertTrue(is_valid_point(p("1", "1", 1)))
        self.assertFalse(is_valid_point(p("1", "1", 1, i_status="BELOW_RANGE")))
        self.assertFalse(is_valid_point(p("1", "1", 1, v_status="STALE")))

    def test_calculate_u01ma_and_alpha_exact_decimal(self) -> None:
        from voltage_current_tester.calculations import calculate_alpha, calculate_u01ma

        points = [
            p("380", "50", 10),
            p("400", "150", 20),
            p("420", "1000", 30),
        ]
        u01 = calculate_u01ma(points)
        self.assertEqual(u01, Decimal("390"))
        alp = calculate_alpha(Decimal("420"), u01)
        self.assertIsNotNone(alp)
        self.assertGreater(alp, Decimal("31"))
        self.assertLess(alp, Decimal("32"))
        # 边界条件：未达 100uA 或 U1mA <= U0.1mA 必须返回 None，绝不外推
        self.assertIsNone(calculate_u01ma([p("100", "20", 1), p("200", "80", 2)]))
        self.assertIsNone(calculate_alpha(Decimal("390"), Decimal("390")))
        self.assertIsNone(calculate_alpha(Decimal("380"), Decimal("390")))
        self.assertIsNone(calculate_alpha(None, Decimal("390")))


if __name__ == "__main__":
    unittest.main()
