"""新安江模型正向模拟主流程（纯函数，无外部 I/O）。

控制流对齐参考实现 ``xaj_model.simulate`` 第 155-183 行，并额外提供逐时段
水量平衡记录与状态截断告警。``u_conv`` 由调用方从 basin 配置注入（缺省使用
参考教学流域的兜底值），``tol`` / ``floor`` 可由 mechanics 配置注入。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

from .evapotranspire import evapotranspire
from .route import DEFAULT_DT_H, DEFAULT_U_CONV, muskingum, route
from .runoff import runoff
from .split_sources import split_sources
from .types import (
    BalanceRecord,
    SimulationResult,
    WaterBalanceWarning,
    check_param_keys,
    check_state_keys,
)
from .water_balance import check_event_closure, check_soil_balance, make_warning


def simulate(
    P: Sequence[float],
    EM: Sequence[float],
    prm: Mapping[str, float],
    state0: Mapping[str, float],
    *,
    u_conv: float | None = None,
    tol: float = 1e-6,
    floor: float = 1.0,
    dt_h: float | None = None,
) -> SimulationResult:
    """运行一场洪水的过程模拟。

    ``u_conv`` 建议由调用方传入 ``load_basin_config()["basin"]["u_conv"]``；
    未传入时回退为 ``2000 / (3.6 * 6)``（教学版流域面积/时段长）。
    ``dt_h`` 为河道演算的时段长，未传入时回退 6 h（与教学版数据一致）。
    """
    check_param_keys(prm)
    check_state_keys(state0)
    P_arr = np.asarray(P, float)
    EM_arr = np.asarray(EM, float)
    n = len(P_arr)
    WM = prm["WUM"] + prm["WLM"] + prm["WDM"]

    warnings: list[WaterBalanceWarning] = []
    balances: list[BalanceRecord] = []

    # 初始状态容错（参考 159-161）：只截上界，逐项记录告警。
    WU = min(state0["WU"], prm["WUM"])
    WL = min(state0["WL"], prm["WLM"])
    WD = min(state0["WD"], prm["WDM"])
    S = min(state0["S"], prm["SM"])
    for variable, raw, clamped in (
        ("WU", state0["WU"], WU),
        ("WL", state0["WL"], WL),
        ("WD", state0["WD"], WD),
        ("S", state0["S"], S),
    ):
        if raw != clamped:
            warnings.append(
                make_warning(0, variable, raw, clamped, "初始状态超过容量上限")
            )

    QS0 = state0.get("QS", 0.0)
    QI0, QG0 = state0["QI"], state0["QG"]
    W_start = WU + WL + WD
    S_start = S
    trunc_w_total = 0.0
    trunc_s_total = 0.0
    E_a = np.zeros(n)
    R_a = np.zeros(n)
    W_a = np.zeros(n)
    S_a = np.zeros(n)
    RSs = np.zeros(n)
    RIa = np.zeros(n)
    RGa = np.zeros(n)

    conv = DEFAULT_U_CONV if u_conv is None else float(u_conv)
    for t in range(n):
        W0 = WU + WL + WD  # 时段初（降雨前）土壤蓄水
        EP = prm["K"] * EM_arr[t]
        # evapotranspire 的土层返回量被下游按土壤水量平衡重新分配，此处仅取 E。
        E, _eu, _el, _ed = evapotranspire(P_arr[t], EP, WU, WL, WD, prm)
        PE = P_arr[t] - E
        R, R_perm, RIM, FR, W_over = runoff(max(PE, 0.0), W0, prm)

        # 土壤库更新：初始状态已截上界故 W0 <= WM，W1_raw 与参考
        # min(W0, WM) + PE - (R - W_over) 代数等价（浮点运算顺序亦一致）。
        W1_raw = W0 + PE - R_perm
        W1 = min(max(W1_raw, 0.0), WM)
        trunc_w = W1_raw - W1
        balances.append(
            check_soil_balance(
                t, P_arr[t], E, R_perm, W_over, W0, W1_raw, W1, trunc_w, tol, floor
            )
        )
        if trunc_w != 0.0:
            warnings.append(
                make_warning(t, "W", W1_raw, W1, "土壤蓄水越界截断")
            )
        trunc_w_total += abs(trunc_w)
        WU = min(W1, prm["WUM"])
        WL = min(max(W1 - WU, 0.0), prm["WLM"])
        WD = max(W1 - WU - WL, 0.0)

        # 三水源划分（仅透水面积产流部分）；自由水守恒断言在内部完成。
        S_before = S
        RS, RI, RG, S = split_sources(
            R_perm, FR, S, prm, collector=warnings, tol=tol, floor=floor, step=t
        )
        # 自由水下界截断量单独累计，供整场闭合校验使用（上界溢出已补回 RS）。
        S_raw = S_before + R_perm - (RS + RI + RG)
        trunc_s_total += abs(min(S_raw - S, 0.0))
        RSs[t] = RS + RIM + W_over  # 不透水产流与串层溢出直接进入地表
        RIa[t], RGa[t] = RI, RG
        E_a[t], R_a[t], W_a[t], S_a[t] = E, R + RIM, W1, S

    QS, QI, QG = route(RSs, RIa, RGa, QS0, QI0, QG0, prm, u_conv=conv)
    Q_in = QS + QI + QG  # 流域出口（入库断面）流量
    Q = muskingum(Q_in, prm["KE"], prm["X"], dt_h=DEFAULT_DT_H if dt_h is None else float(dt_h))

    closure = check_event_closure(
        P_arr,
        E_a,
        RSs + RIa + RGa,  # 三水源实际出流，串联土壤库与自由水库两侧
        W_a,
        S_a,
        W_start=W_start,
        S_start=S_start,
        trunc_soil=trunc_w_total,
        trunc_free=trunc_s_total,
        impervious=prm["IM"],
        tol=tol,
        floor=floor,
    )

    return SimulationResult(
        Q=Q,
        Q_in=Q_in,
        QS=QS,
        QI=QI,
        QG=QG,
        R=R_a,
        E=E_a,
        W=W_a,
        S=S_a,
        RS_mm=RSs,
        RI_mm=RIa,
        RG_mm=RGa,
        state_end={
            "WU": WU,
            "WL": WL,
            "WD": WD,
            "S": S,
            "QS": QS[-1],
            "QI": QI[-1],
            "QG": QG[-1],
        },
        warnings=warnings,
        balances=balances,
        closure=closure,
    )
