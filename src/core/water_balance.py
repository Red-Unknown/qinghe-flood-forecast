"""逐时段水量平衡断言与截断告警（纯函数，无外部 I/O）。

截断是合法行为，必须单独记账：残差里先扣除截断量，再用相对容差判定守恒，
避免正常的上下界截断造成误报。
"""
from __future__ import annotations

from .types import BalanceRecord, WaterBalanceWarning


def _require(condition: bool, message: str) -> None:
    """正常情况使用 assert；若解释器以 -O 运行（assert 被禁用）则抛 ValueError。"""
    if __debug__:
        assert condition, message
    elif not condition:
        raise ValueError(message)


def make_warning(
    step: int, variable: str, raw: float, clamped: float, reason: str
) -> WaterBalanceWarning:
    """构造一条状态截断告警，delta = clamped - raw。"""
    return WaterBalanceWarning(
        step=int(step),
        variable=str(variable),
        raw=float(raw),
        clamped=float(clamped),
        delta=float(clamped) - float(raw),
        reason=str(reason),
    )


def check_soil_balance(
    step: int,
    P: float,
    E: float,
    R_perm: float,
    W_over: float,
    W0: float,
    W1_raw: float,
    W1: float,
    trunc_w: float,
    tol: float,
    floor: float,
) -> BalanceRecord:
    """检查张力水（三层土壤）逐时段守恒。

    恒等式：(P - E - R_perm - W_over) - (W1 - W0) - trunc_w == 0。
    其中 ``R_perm`` 为 ``R - W_over``，串层溢出 ``W_over`` 直接产流、不过土壤库。
    """
    residual = (P - E - R_perm - W_over) - (W1 - W0) - trunc_w
    limit = tol * max(P, floor)
    message = (
        f"土壤水量不平衡 @step={step}: 残差={residual!r}, 允许={limit!r} "
        f"(P={P!r}, E={E!r}, R_perm={R_perm!r}, W_over={W_over!r}, "
        f"W0={W0!r}, W1_raw={W1_raw!r}, W1={W1!r}, trunc_w={trunc_w!r})"
    )
    _require(abs(residual) < limit, message)
    return BalanceRecord(
        step=int(step),
        p=float(P),
        e=float(E),
        r_perm=float(R_perm),
        w_over=float(W_over),
        w0=float(W0),
        w1_raw=float(W1_raw),
        w1=float(W1),
        trunc_w=float(trunc_w),
        residual=float(residual),
    )


def check_freewater_balance(
    step: int,
    R_perm: float,
    RS: float,
    RI: float,
    RG: float,
    S0: float,
    S_raw: float,
    S1: float,
    trunc_s: float,
    tol: float,
    floor: float,
) -> None:
    """检查自由水蓄水库逐时段守恒（RS 为溢出补回后的地表径流）。

    恒等式：R_perm - (RS + RI + RG) - (S1 - S0) - trunc_s == 0。
    ``trunc_s`` 只记下界截断（S_raw < 0）；上界溢出已补回 RS，不是截断。
    """
    residual = R_perm - (RS + RI + RG) - (S1 - S0) - trunc_s
    limit = tol * max(R_perm, floor)
    message = (
        f"自由水量不平衡 @step={step}: 残差={residual!r}, 允许={limit!r} "
        f"(R_perm={R_perm!r}, RS={RS!r}, RI={RI!r}, RG={RG!r}, "
        f"S0={S0!r}, S_raw={S_raw!r}, S1={S1!r}, trunc_s={trunc_s!r})"
    )
    _require(abs(residual) < limit, message)
