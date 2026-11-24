"""精度评定指标（纯函数）。

DC / RMSE 公式严格对齐参考实现 ``xaj_model.dc_coefficient`` / ``rmse``。
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def dc_coefficient(Q_obs: Sequence[float], Q_sim: Sequence[float]) -> float:
    """确定性系数 DC = 1 - Σ(Qobs-Qsim)² / Σ(Qobs-Q̄obs)²。"""
    Q_obs_arr = np.asarray(Q_obs, float)
    Q_sim_arr = np.asarray(Q_sim, float)
    return float(
        1.0
        - np.sum((Q_obs_arr - Q_sim_arr) ** 2)
        / np.sum((Q_obs_arr - Q_obs_arr.mean()) ** 2)
    )


def rmse(Q_obs: Sequence[float], Q_sim: Sequence[float]) -> float:
    """均方根误差。"""
    return float(np.sqrt(np.mean((np.asarray(Q_obs) - np.asarray(Q_sim)) ** 2)))


def peak_error(Q_obs: Sequence[float], Q_sim: Sequence[float]) -> float:
    """峰值相对误差（%），``(Qsim_peak - Qobs_peak) / Qobs_peak * 100``。"""
    q_obs = np.asarray(Q_obs, float)
    q_sim = np.asarray(Q_sim, float)
    return float((q_sim.max() - q_obs.max()) / q_obs.max() * 100.0)


def peak_time_error(
    Q_obs: Sequence[float],
    Q_sim: Sequence[float],
    times: Sequence[float] | None = None,
) -> float:
    """峰现时间误差：无 times 时为时段步差，给出 times 时为实际时间差。"""
    q_obs = np.asarray(Q_obs, float)
    q_sim = np.asarray(Q_sim, float)
    i_obs = int(np.argmax(q_obs))
    i_sim = int(np.argmax(q_sim))
    if times is None:
        return float(i_sim - i_obs)
    t = np.asarray(times, float)
    return float(t[i_sim] - t[i_obs])
