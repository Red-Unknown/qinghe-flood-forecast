"""汇流：三水源线性水库 + 马斯京根河道演算（纯函数）。

线性水库部分对齐参考实现第 116-129 行，马斯京根部分对齐第 132-143 行。
换算系数 ``u_conv = F / (3.6 * dt_h)`` 由调用方配置注入；仅在没有提供时
回退到参考教学流域的兜底值。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .water_balance import _require

DEFAULT_U_CONV = 2000.0 / (3.6 * 6.0)
# 教学版数据包的时段长；仅在调用方未从 basin 配置注入时回退使用。
DEFAULT_DT_H = 6.0


def resolve_u_conv(prm: Mapping[str, Any], u_conv: float | None = None) -> float:
    """解析流量换算系数：显式参数 > prm 内配置 > 兜底默认值。"""
    if u_conv is not None:
        return float(u_conv)
    if "u_conv" in prm:
        return float(prm["u_conv"])
    if "area_km2" in prm and "dt_h" in prm:
        return float(prm["area_km2"]) / (3.6 * float(prm["dt_h"]))
    return DEFAULT_U_CONV


def route(
    RS_seq: Sequence[float],
    RI_seq: Sequence[float],
    RG_seq: Sequence[float],
    QS0: float,
    QI0: float,
    QG0: float,
    prm: Mapping[str, Any],
    *,
    u_conv: float | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """三水源线性水库汇流，返回 (QS, QI, QG)，单位 m³/s。"""
    RS_s = np.asarray(RS_seq, float)
    RI_a = np.asarray(RI_seq, float)
    RG_a = np.asarray(RG_seq, float)
    n = len(RS_s)
    CS, CI, CG = prm["CS"], prm["CI"], prm["CG"]
    conv = resolve_u_conv(prm, u_conv)
    QS = np.zeros(n)
    QI = np.zeros(n)
    QG = np.zeros(n)
    qs, qi, qg = QS0, QI0, QG0
    for t in range(n):
        qs = CS * qs + (1.0 - CS) * conv * RS_s[t]
        qi = CI * qi + (1.0 - CI) * conv * RI_a[t]
        qg = CG * qg + (1.0 - CG) * conv * RG_a[t]
        QS[t], QI[t], QG[t] = qs, qi, qg
    return QS, QI, QG


def muskingum(
    I: Sequence[float],  # noqa: E741 - 与参考实现参数名保持一致
    KE: float,
    x: float,
    dt_h: float = 6.0,
    *,
    u_conv: float | None = None,
) -> np.ndarray:
    """马斯京根河道演算：KE 为河段传播时间(h)，x 为楔蓄权重(0~0.5)。

    ``u_conv`` 仅为与 :func:`route` 保持统一的可选调用签名而保留；入流已是
    m³/s，河道演算本身不使用该系数。
    """
    del u_conv
    dt = dt_h
    den = KE - KE * x + 0.5 * dt
    C0 = (0.5 * dt - KE * x) / den
    C1 = (0.5 * dt + KE * x) / den
    C2 = (KE - KE * x - 0.5 * dt) / den
    _require(
        abs(C0 + C1 + C2 - 1.0) < 1e-12,
        f"马斯京根系数必须满足 C0+C1+C2==1，实际为 {C0 + C1 + C2!r}",
    )
    inflow = np.asarray(I, float)
    outflow = np.zeros(len(inflow))
    outflow[0] = inflow[0]
    for t in range(1, len(inflow)):
        outflow[t] = C0 * inflow[t] + C1 * inflow[t - 1] + C2 * outflow[t - 1]
    return outflow
