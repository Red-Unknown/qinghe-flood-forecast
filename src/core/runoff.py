"""蓄满产流（纯函数）。

公式严格对齐参考实现 ``xaj_model.runoff`` 第 69-84 行，仅额外显式返回
``R_perm = R - W_over``（透水面积产流），便于水量平衡断言。
"""
from __future__ import annotations

from collections.abc import Mapping


def runoff(
    PE: float,
    W0: float,
    prm: Mapping[str, float],
) -> tuple[float, float, float, float, float]:
    """计算时段产流。

    返回 ``(R, R_perm, RIM, FR, W_over)``：
    ``R`` 为总产流，``R_perm`` 为透水面积产流，``RIM`` 为不透水面积直接产流，
    ``FR`` 为透水面积产流比，``W_over`` 为土层串层溢出（直接产流、绕过土壤库）。
    """
    WM = prm["WUM"] + prm["WLM"] + prm["WDM"]
    B, IM = prm["B"], prm["IM"]
    W_over = max(W0 - WM, 0.0)  # 土层串层溢出的水，直接产流
    W = min(W0, WM)
    if PE <= 0.0:
        return W_over, 0.0, 0.0, 0.0, W_over
    WMM = WM * (1.0 + B)
    A0 = WMM * (1.0 - (1.0 - W / WM) ** (1.0 / (1.0 + B)))
    if PE + A0 < WMM:
        R = PE - WM + W + WM * (1.0 - (PE + A0) / WMM) ** (1.0 + B)
    else:
        R = PE - (WM - W)
    R = max(R, 0.0) + W_over
    RIM = PE * IM  # 不透水面积直接产流
    FR = max(R - W_over, 0.0) / PE  # 透水面积产流比（供水水源划分用）
    R_perm = R - W_over
    return R, R_perm, RIM, FR, W_over
