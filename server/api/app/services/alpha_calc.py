"""纯 Decimal 非线性系数 α（Alpha）与 U0.1mA 插值计算模块。

规则与桌面端 calculations.py 严格一致：
- 使用独立 Decimal Context(prec=28, rounding=ROUND_HALF_EVEN)；
- U0.1mA 按采集顺序查找第一组满足 I1 < 100µA <= I2 且严格单调递增（V2 > V1, I2 > I1）的相邻点；
- α = 1 / log10(U1mA / U0.1mA)，仅当 U1mA > U0.1mA > 0 且 log10 > 0 时有效，绝不做外推或末点替代。
"""

from __future__ import annotations

from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_EVEN
from typing import Any, Sequence

_CALC_CTX = Context(prec=28, rounding=ROUND_HALF_EVEN)
_TARGET_01MA = Decimal("100")
_ONE = Decimal("1")
_MAX_REASONABLE_ALPHA = Decimal("9999")


def _to_dec(val: Any) -> Decimal | None:
    if val is None or val == "":
        return None
    try:
        d = Decimal(str(val))
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def calculate_u01ma_from_samples(samples: Sequence[Any]) -> Decimal | None:
    """从归档采样点 [[voltage_v, current_ua, out, seq], ...] 按序插值 U0.1mA(V)。"""
    pts: list[tuple[Decimal, Decimal, int | None]] = []
    for row in samples or ():
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        v = _to_dec(row[0])
        i = _to_dec(row[1])
        if v is None or i is None:
            continue
        out_val = int(row[2]) if len(row) >= 3 and row[2] is not None else None
        pts.append((v, i, out_val))

    if len(pts) < 2:
        return None

    for (v1, i1, out1), (v2, i2, out2) in zip(pts, pts[1:]):
        if not (i1 < _TARGET_01MA <= i2):
            continue
        if v2 <= v1 or i2 <= i1:
            return None
        if out1 is not None and out2 is not None and out2 < out1:
            return None
        if i2 == _TARGET_01MA:
            return v2
        denom = _CALC_CTX.subtract(i2, i1)
        if denom == 0:
            return None
        ratio = _CALC_CTX.divide(_CALC_CTX.subtract(_TARGET_01MA, i1), denom)
        return _CALC_CTX.add(v1, _CALC_CTX.multiply(ratio, _CALC_CTX.subtract(v2, v1)))
    return None


def calculate_alpha(u1ma_v: Decimal | float | str | None, u01ma_v: Decimal | float | str | None) -> Decimal | None:
    """纯 Decimal 计算非线性系数 α = 1 / log10(U1mA / U0.1mA)。

    与桌面端 calculations.calculate_alpha 对齐：不在返回值上 quantize，
    入库展示精度由 ORM/列类型决定。
    """
    u1 = _to_dec(u1ma_v)
    u01 = _to_dec(u01ma_v)
    if u1 is None or u01 is None:
        return None
    if u01 <= 0 or u1 <= u01:
        return None
    ratio = _CALC_CTX.divide(u1, u01)
    log10_r = _CALC_CTX.log10(ratio)
    if not log10_r.is_finite() or log10_r <= 0:
        return None
    alpha = _CALC_CTX.divide(_ONE, log10_r)
    if not alpha.is_finite() or alpha <= 0 or alpha > _MAX_REASONABLE_ALPHA:
        return None
    return alpha


def resolve_u01ma_and_alpha(
    *,
    u1ma_v: Decimal | None,
    samples: Sequence[Any],
    provided_u01ma: Decimal | None = None,
    provided_alpha: Decimal | None = None,
) -> tuple[Decimal | None, Decimal | None]:
    """优先保留客户端精确传值，缺失时由曲线点自动回补，确保全量一致。"""
    u01 = provided_u01ma
    if u01 is None and samples:
        u01 = calculate_u01ma_from_samples(samples)
    alpha = provided_alpha
    if alpha is None and u1ma_v is not None and u01 is not None:
        alpha = calculate_alpha(u1ma_v, u01)
    return u01, alpha
