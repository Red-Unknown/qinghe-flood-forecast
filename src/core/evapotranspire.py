"""三层蒸散发（纯函数）。

分支逻辑严格对齐参考实现 ``xaj_model.evapotranspire`` 第 47-58 行。
参考实现返回更新后的 (WU, WL, WD)，但主流程会用土壤水量平衡重新分配三
层蓄水，故这里返回分解量 (EU, EL, ED)，不回写/修改传入的蓄水状态。
"""
from __future__ import annotations

from collections.abc import Mapping


def evapotranspire(
    P: float,
    EP: float,
    WU: float,
    WL: float,
    WD: float,
    prm: Mapping[str, float],
) -> tuple[float, float, float, float]:
    """计算时段蒸散发总量及其三层分量。

    返回 ``(E, EU, EL, ED)``，其中 ``E = EU + EL + ED``。
    """
    _WUM, WLM, C = prm["WUM"], prm["WLM"], prm["C"]
    if WU + P >= EP:
        EU, EL, ED = EP, 0.0, 0.0
    else:
        EU = WU + P
        if WL >= C * WLM:
            EL, ED = min((EP - EU) * WL / WLM, WL), 0.0
        elif WL >= C * (EP - EU):
            EL, ED = C * (EP - EU), 0.0
        else:
            EL = WL
            ED = min(C * (EP - EU) - EL, WD)  # 深层蒸散发不超过深层蓄水
    return EU + EL + ED, EU, EL, ED
