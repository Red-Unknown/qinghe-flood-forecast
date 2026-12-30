"""实时滚动校正（O1）：严格因果的状态反馈校正（纯函数，无外部 I/O）。

每一步先在不吸收当期实测流量的前提下给出预报值，确保零未来信息泄露；
再根据实测与预报的残差，按增益系数 ``gain`` 回调三水源线性水库出流与
自由水蓄量，让下一时段的状态更贴近真实水文过程。
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .evapotranspire import evapotranspire
from .metrics import dc_coefficient, peak_error, peak_time_error, rmse
from .route import DEFAULT_DT_H, DEFAULT_U_CONV
from .runoff import runoff
from .simulate import simulate
from .split_sources import split_sources
from .types import check_param_keys, check_state_keys


def _muskingum_coeffs(ke: float, x: float, dt_h: float) -> tuple[float, float, float]:
    den = ke - ke * x + 0.5 * dt_h
    c0 = (0.5 * dt_h - ke * x) / den
    c1 = (0.5 * dt_h + ke * x) / den
    c2 = (ke - ke * x - 0.5 * dt_h) / den
    if abs(c0 + c1 + c2 - 1.0) >= 1e-12:
        raise ValueError(f"马斯京根系数必须满足 C0+C1+C2==1，实际为 {c0 + c1 + c2!r}")
    return c0, c1, c2


def _metrics_dict(q_obs: np.ndarray, q_sim: np.ndarray) -> dict[str, float | None]:
    valid = np.isfinite(q_obs) & np.isfinite(q_sim)
    if int(np.sum(valid)) < 2:
        return {"dc": None, "rmse": None, "peak_error": None, "time_error": None}
    obs_v = q_obs[valid]
    sim_v = q_sim[valid]
    return {
        "dc": float(dc_coefficient(obs_v, sim_v)),
        "rmse": float(rmse(obs_v, sim_v)),
        "peak_error": float(peak_error(obs_v, sim_v)),
        "time_error": float(peak_time_error(obs_v, sim_v)),
    }


def _step_physics(
    p_val: float,
    em_val: float,
    state: dict[str, float],
    prm: Mapping[str, float],
    *,
    conv: float,
    wm: float,
    c0: float,
    c1: float,
    c2: float,
    is_first: bool,
    tol: float,
    floor: float,
) -> tuple[float, float, dict[str, float]]:
    wu, wl, wd, s = state["WU"], state["WL"], state["WD"], state["S"]
    qs, qi, qg = state["QS"], state["QI"], state["QG"]
    w0 = wu + wl + wd
    ep = prm["K"] * em_val
    e_val, _eu, _el, _ed = evapotranspire(p_val, ep, wu, wl, wd, prm)
    pe = p_val - e_val
    _r, r_perm, rim, fr, w_over = runoff(max(pe, 0.0), w0, prm)

    w1_raw = w0 + pe - r_perm
    w1 = min(max(w1_raw, 0.0), wm)
    wu_next = min(w1, prm["WUM"])
    wl_next = min(max(w1 - wu_next, 0.0), prm["WLM"])
    wd_next = max(w1 - wu_next - wl_next, 0.0)

    rs, ri, rg, s_next = split_sources(
        r_perm, fr, s, prm, collector=None, tol=tol, floor=floor, step=0
    )
    rs_total = rs + rim + w_over

    cs, ci, cg = prm["CS"], prm["CI"], prm["CG"]
    qs_next = cs * qs + (1.0 - cs) * conv * rs_total
    qi_next = ci * qi + (1.0 - ci) * conv * ri
    qg_next = cg * qg + (1.0 - cg) * conv * rg
    q_in = qs_next + qi_next + qg_next
    if is_first:
        q_out = q_in
    else:
        q_out = c0 * q_in + c1 * state["q_in_prev"] + c2 * state["q_prev"]
    q_out = max(float(q_out), 0.0)

    next_state = {
        "WU": wu_next,
        "WL": wl_next,
        "WD": wd_next,
        "S": s_next,
        "QS": qs_next,
        "QI": qi_next,
        "QG": qg_next,
        "q_in_prev": q_in,
        "q_prev": q_out,
    }
    return q_out, q_in, next_state


def simulate_rolling_correction(
    P: Sequence[float],
    EM: Sequence[float],
    q_obs: Sequence[float | None],
    prm: Mapping[str, float],
    state0: Mapping[str, float],
    *,
    gain: float = 0.35,
    lead_steps: int = 1,
    warmup_steps: int = 2,
    free_water_weight: float = 0.15,
    u_conv: float | None = None,
    dt_h: float | None = None,
    tol: float = 1e-6,
    floor: float = 1.0,
) -> dict[str, Any]:
    """执行滚动状态反馈实时校正，返回开环/校正流量、指标提升与逐时段轨迹。"""
    check_param_keys(prm)
    check_state_keys(state0)
    if not (0.0 <= gain <= 1.0):
        raise ValueError(f"反馈增益 gain 必须在 [0, 1] 内，实际为 {gain}")
    if lead_steps < 1:
        raise ValueError(f"预见步数 lead_steps 必须 >= 1，实际为 {lead_steps}")
    if warmup_steps < 0:
        raise ValueError(f"预热步数 warmup_steps 必须 >= 0，实际为 {warmup_steps}")

    p_arr = np.asarray(P, dtype=float)
    em_arr = np.asarray(EM, dtype=float)
    obs_arr = np.asarray(
        [math.nan if v is None else float(v) for v in q_obs], dtype=float
    )
    if not (len(p_arr) == len(em_arr) == len(obs_arr)):
        raise ValueError("P、EM 与 q_obs 序列长度必须一致")

    n = len(p_arr)
    conv = DEFAULT_U_CONV if u_conv is None else float(u_conv)
    dt = DEFAULT_DT_H if dt_h is None else float(dt_h)
    wm = prm["WUM"] + prm["WLM"] + prm["WDM"]
    c0, c1, c2 = _muskingum_coeffs(prm["KE"], prm["X"], dt)

    open_result = simulate(
        p_arr, em_arr, prm, state0, u_conv=conv, dt_h=dt, tol=tol, floor=floor
    )
    q_open = np.asarray(open_result.Q, dtype=float)

    if gain == 0.0:
        q_corr = q_open.copy()
        trace = [
            {
                "step": t,
                "q_open": float(q_open[t]),
                "q_corr": float(q_corr[t]),
                "q_obs": None if math.isnan(obs_arr[t]) else float(obs_arr[t]),
                "residual": 0.0,
                "adj_q": 0.0,
                "s_after": float(open_result.S[t]),
            }
            for t in range(n)
        ]
    else:
        q_corr = np.full(n, math.nan, dtype=float)
        state = {
            "WU": min(float(state0["WU"]), prm["WUM"]),
            "WL": min(float(state0["WL"]), prm["WLM"]),
            "WD": min(float(state0["WD"]), prm["WDM"]),
            "S": min(float(state0["S"]), prm["SM"]),
            "QS": float(state0.get("QS", 0.0)),
            "QI": float(state0["QI"]),
            "QG": float(state0["QG"]),
            "q_in_prev": 0.0,
            "q_prev": 0.0,
        }
        trace: list[dict[str, Any]] = []
        for t in range(n):
            q_pred_step, _q_in, state = _step_physics(
                float(p_arr[t]),
                float(em_arr[t]),
                state,
                prm,
                conv=conv,
                wm=wm,
                c0=c0,
                c1=c1,
                c2=c2,
                is_first=(t == 0),
                tol=tol,
                floor=floor,
            )
            # 严格因果：先在不吸收 q_obs[t] 的前提下产出预报值
            if lead_steps == 1:
                q_corr[t] = q_pred_step
            else:
                target = t + lead_steps - 1
                if target < n:
                    temp = dict(state)
                    q_future = q_pred_step
                    for k in range(t + 1, target + 1):
                        q_future, _qf_in, temp = _step_physics(
                            float(p_arr[k]),
                            float(em_arr[k]),
                            temp,
                            prm,
                            conv=conv,
                            wm=wm,
                            c0=c0,
                            c1=c1,
                            c2=c2,
                            is_first=False,
                            tol=tol,
                            floor=floor,
                        )
                    q_corr[target] = q_future

            residual = 0.0
            adj_q = 0.0
            if t >= warmup_steps and math.isfinite(obs_arr[t]):
                residual = float(obs_arr[t]) - q_pred_step
                adj_q = gain * residual
                total_comp = state["QS"] + state["QI"] + state["QG"]
                if total_comp > 1e-9:
                    ws = state["QS"] / total_comp
                    wi = state["QI"] / total_comp
                    wg = state["QG"] / total_comp
                else:
                    ws, wi, wg = 0.5, 0.3, 0.2
                state["QS"] = max(state["QS"] + adj_q * ws, 0.0)
                state["QI"] = max(state["QI"] + adj_q * wi, 0.0)
                state["QG"] = max(state["QG"] + adj_q * wg, 0.0)
                state["q_in_prev"] = state["QS"] + state["QI"] + state["QG"]
                state["q_prev"] = max(q_pred_step + adj_q, 0.0)
                if free_water_weight > 0.0 and conv > 0.0:
                    delta_s = free_water_weight * adj_q / conv
                    state["S"] = min(max(state["S"] + delta_s, 0.0), float(prm["SM"]))

            recorded_corr = q_corr[t] if math.isfinite(q_corr[t]) else q_pred_step
            trace.append(
                {
                    "step": t,
                    "q_open": float(q_open[t]),
                    "q_corr": float(recorded_corr),
                    "q_obs": None if math.isnan(obs_arr[t]) else float(obs_arr[t]),
                    "residual": float(residual),
                    "adj_q": float(adj_q),
                    "s_after": float(state["S"]),
                }
            )
        # 对 lead_steps > 1 前几个尚未被前瞻覆盖的步补齐开环基线，便于绘图
        for t in range(n):
            if math.isnan(q_corr[t]):
                q_corr[t] = q_open[t]

    metrics_open = _metrics_dict(obs_arr, q_open)
    metrics_corrected = _metrics_dict(obs_arr, q_corr)
    delta_dc = None
    delta_rmse = None
    rmse_reduction_pct = None
    if metrics_open["dc"] is not None and metrics_corrected["dc"] is not None:
        delta_dc = float(metrics_corrected["dc"] - metrics_open["dc"])
    if metrics_open["rmse"] is not None and metrics_corrected["rmse"] is not None:
        delta_rmse = float(metrics_corrected["rmse"] - metrics_open["rmse"])
        if metrics_open["rmse"] > 0.0:
            rmse_reduction_pct = float(
                (metrics_open["rmse"] - metrics_corrected["rmse"])
                / metrics_open["rmse"]
                * 100.0
            )

    return {
        "q_open": q_open,
        "q_corr": q_corr,
        "metrics_open": metrics_open,
        "metrics_corrected": metrics_corrected,
        "improvement": {
            "delta_dc": delta_dc,
            "delta_rmse": delta_rmse,
            "rmse_reduction_pct": rmse_reduction_pct,
        },
        "trace": trace,
    }
