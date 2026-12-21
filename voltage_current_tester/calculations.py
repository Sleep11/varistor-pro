"""协议 0.3 的纯 Decimal 计算:U1mA、0.75U1mA 与 I75。

契约来源:氧化锌电阻片高压测试程序升级方案.md §10。
所有计算使用独立 Decimal Context(prec=28, rounding=ROUND_HALF_EVEN),
不修改进程全局 Context;0.75 使用 Decimal("0.75")。
显示量化不得回写本模块的计算结果。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN
from typing import Sequence

_CALC_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)
_HALF_POINT = Decimal("0.75")
_POINT_01MA = Decimal("100")
_ONE = Decimal("1")
_MAX_REASONABLE_ALPHA = Decimal("9999")

# 协议 0.3 的 I_STATUS / V_STATUS 有效枚举(与 protocol.py 保持一致,避免循环导入)
_VALID_STATUS = frozenset({"OK", "BELOW_RANGE", "OVER_RANGE", "DISCONNECTED",
                           "SATURATED", "STALE", "UNCALIBRATED", "FAULT"})


class CalculationError(ValueError):
    """计算输入非法。"""


def _add(a: Decimal, b: Decimal) -> Decimal:
    return _CALC_CONTEXT.add(a, b)


def _sub(a: Decimal, b: Decimal) -> Decimal:
    return _CALC_CONTEXT.subtract(a, b)


def _mul(a: Decimal, b: Decimal) -> Decimal:
    return _CALC_CONTEXT.multiply(a, b)


def _div(a: Decimal, b: Decimal) -> Decimal:
    return _CALC_CONTEXT.divide(a, b)


@dataclass(frozen=True)
class MeasurementPoint:
    """协议 0.3 DATA 的采样点(计算视角)。

    仅包含计算需要的字段;协议层负责把完整 DATA 转换为本类型。
    out 必须严格递增、v_status/i_status 使用协议枚举。
    """

    voltage_v: Decimal
    current_ua: Decimal
    out: int
    v_status: str = "OK"
    i_status: str = "OK"


def is_valid_point(point: MeasurementPoint) -> bool:
    """只有 V_STATUS=OK、I_STATUS=OK 且 V>=0、I>=0 的点可参与精确插值。

    负电压/负电流点及 BELOW_RANGE 等非 OK 状态点均视为无效点,不参与插值并隔断相邻有效点。
    """
    return (
        point.v_status == "OK"
        and point.i_status == "OK"
        and point.voltage_v >= 0
        and point.current_ua >= 0
    )


def calculate_u1ma(points: Sequence[MeasurementPoint], limit: Decimal) -> Decimal | None:
    """按采集顺序从升压曲线插值 U1mA(§10.2)。

    规则:
    - 保持原始采集顺序,不按电压或电流重新排序;
    - 使用第一组满足 I1 < LIMIT <= I2 的连续相邻有效采样点;
      两点之间出现无效采样(BELOW_RANGE/故障等)不得跨段拼接;
    - 两点必须 OUT2 > OUT1、V2 > V1、I2 > I1,任一不满足则结果无效;
    - 有效点恰好 I == LIMIT 且前一点为有效的 I < LIMIT 采样并满足单调,
      直接使用该点 V;
    - 没有阈值前有效点、没有阈值跨越则返回 None;
    - 重复电流(分母为零)不插值。
    """
    if limit <= 0:
        raise CalculationError("limit must be positive")
    if not points:
        return None
    for left, right in zip(points, points[1:]):
        if not (is_valid_point(left) and is_valid_point(right)):
            continue
        if not (left.current_ua < limit <= right.current_ua):
            continue
        monotonic = right.out > left.out and right.voltage_v > left.voltage_v \
            and right.current_ua > left.current_ua
        if not monotonic:
            return None
        if right.current_ua == limit:
            return right.voltage_v
        denominator = _sub(right.current_ua, left.current_ua)
        if denominator == 0:
            return None
        return _add(
            left.voltage_v,
            _div(_mul(_sub(limit, left.current_ua), _sub(right.voltage_v, left.voltage_v)), denominator),
        )
    return None


def calculate_v75(u1ma: Decimal) -> Decimal:
    """V75 = 0.75 * U1mA,使用 Decimal("0.75")。"""
    return _mul(_HALF_POINT, u1ma)


def calculate_i75(points: Sequence[MeasurementPoint], v75: Decimal) -> Decimal | None:
    """按采集顺序在 V75 附近相邻有效点插值 I75(§10.3 及 2026-11-25 边界收紧)。

    规则:
    - 使用第一组满足 V3 <= V75 <= V4 的连续相邻有效点;
    - 两点均须 V_STATUS=OK、I_STATUS=OK 且 V>=0、I>=0;无效点隔断相邻对;
    - 相邻有效点电压下降(V_right < V_left)则整段 I75 无效(返回 None),不得用后续回升点补算;
    - 相邻有效点电压相等(等压点)跳过,不使用外推补值。
    """
    if not points:
        return None
    for left, right in zip(points, points[1:]):
        if not (is_valid_point(left) and is_valid_point(right)):
            continue
        if right.voltage_v < left.voltage_v:
            return None
        if left.voltage_v == right.voltage_v:
            continue
        # 电压下降已在上方整段判无效,等压点已跳过;此处仅在升压区间包围 V75 时插值
        if not (left.voltage_v <= v75 <= right.voltage_v):
            continue
        ratio = _div(_sub(v75, left.voltage_v), _sub(right.voltage_v, left.voltage_v))
        return _add(left.current_ua, _mul(ratio, _sub(right.current_ua, left.current_ua)))
    return None


def calculate_u01ma(points: Sequence[MeasurementPoint]) -> Decimal | None:
    """按采集顺序在 0.1mA (100µA) 处插值 U0.1mA(V)，遵循与 U1mA 相同的严格单调与有效点契约。"""
    return calculate_u1ma(points, _POINT_01MA)


def calculate_alpha(u1ma_v: Decimal | None, u01ma_v: Decimal | None) -> Decimal | None:
    """纯 Decimal 计算氧化锌压敏电阻非线性系数 α = 1 / log10(U1mA / U0.1mA)。"""
    if u1ma_v is None or u01ma_v is None:
        return None
    if u01ma_v <= 0 or u1ma_v <= u01ma_v:
        return None
    ratio = _div(u1ma_v, u01ma_v)
    log10_r = _CALC_CONTEXT.log10(ratio)
    if not log10_r.is_finite() or log10_r <= 0:
        return None
    alpha = _div(_ONE, log10_r)
    if not alpha.is_finite() or alpha <= 0 or alpha > _MAX_REASONABLE_ALPHA:
        return None
    return alpha
