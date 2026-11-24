"""三水源划分 / 自由水蓄水库（纯函数）。

主体公式对齐参考实现 ``xaj_model.split_sources`` 第 91-112 行；自由水蓄量
更新改写为守恒形式 ``S_raw = S0 + R_perm - (RS + RI + RG)``，等价于参考的
``S + R_perm - RB``（此时 RS 尚未加回溢出量，且 RS = RB - RI - RG）。
超过 SM 的溢出量补回地表径流，总量守恒。
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .water_balance import check_freewater_balance, make_warning


def split_sources(
    R_perm: float,
    FR: float,
    S0: float,
    prm: Mapping[str, float],
    *,
    collector: list[Any] | None = None,
    tol: float = 1e-6,
    floor: float = 1.0,
    step: int = 0,
) -> tuple[float, float, float, float]:
    """划分透水面积产流为地表/壤中/地下三水源。

    返回 ``(RS, RI, RG, S1)``，其中 RS 已包含自由水溢出补回量。
    四参数调用保持兼容；``collector`` 用于收集截断告警，
    ``tol`` / ``floor`` 控制自由水守恒断言的相对容差。
    """
    SM, EX, KI, KG = prm["SM"], prm["EX"], prm["KI"], prm["KG"]
    S = min(max(S0, 0.0), SM)  # 容错：率定中 SM 变小时自由水蓄量不越界
    if S != S0 and collector is not None:
        collector.append(
            make_warning(step, "S", S0, S, "初始自由水蓄量越界截断")
        )
    if R_perm <= 0.0 or FR <= 0.0:
        check_freewater_balance(
            step, R_perm, 0.0, 0.0, 0.0, S, S, S, 0.0, tol, floor
        )
        return 0.0, 0.0, 0.0, S
    SMM = SM * (1.0 + EX)
    AU = SMM * (1.0 - (1.0 - S / SM) ** (1.0 / (1.0 + EX)))
    if R_perm + AU < SMM:
        RB = FR * (
            R_perm - (SM - S) + SM * (1.0 - (R_perm + AU) / SMM) ** (1.0 + EX)
        )
    else:
        RB = FR * (R_perm - SM + S)
    RI = KI * S * FR
    RG = KG * S * FR
    if RI + RG > RB:  # 壤中流+地下径流不超过总出流，等比缩减保证守恒
        f = RB / (RI + RG)
        RI, RG = RI * f, RG * f
    RS = max(RB - RI - RG, 0.0)
    # 自由水蓄量更新：ΔS = 产流量 - 三水源出流（守恒形式）；
    # 超过 SM 的溢出部分补回地表径流，下界截断单独记账。
    S_raw = S + R_perm - (RS + RI + RG)
    S1 = min(max(S_raw, 0.0), SM)
    overflow = max(S_raw - SM, 0.0)
    RS = RS + overflow
    trunc_s = min(S_raw - S1, 0.0)  # 只记下界截断；上界溢出已补回 RS
    check_freewater_balance(step, R_perm, RS, RI, RG, S, S_raw, S1, trunc_s, tol, floor)
    if S1 != S_raw and collector is not None:
        reason = (
            "自由水蓄量超出上限，溢出补回地表径流"
            if overflow > 0.0
            else "自由水蓄量低于 0，截断至 0"
        )
        collector.append(make_warning(step, "S", S_raw, S1, reason))
    return RS, RI, RG, S1
