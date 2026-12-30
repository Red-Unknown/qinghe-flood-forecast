"""集合预报（O3）：降雨缩放/时移与多成员置信区间统计（纯函数，无外部 I/O）。"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .metrics import dc_coefficient, rmse


def shift_and_scale_rain(
    series: Sequence[float],
    scale: float,
    shift_steps: int,
) -> np.ndarray:
    """按 ``scale`` 缩放降雨并整体平移 ``shift_steps`` 个时段（负值前移，空位补 0）。"""
    scaled = np.asarray(series, dtype=float) * float(scale)
    n = len(scaled)
    shift = int(shift_steps)
    out = np.zeros(n, dtype=float)
    if n == 0 or abs(shift) >= n:
        return out
    if shift == 0:
        return scaled.copy()
    if shift < 0:
        k = -shift
        out[: n - k] = scaled[k:]
    else:
        out[shift:] = scaled[: n - shift]
    return out


def summarize_ensemble(
    members: Sequence[Mapping[str, Any]],
    q_obs: Sequence[float | None] | None,
    business: Mapping[str, Any],
) -> dict[str, Any]:
    """汇总集合成员过程线，输出逐时段分位数、风险概率与实测覆盖率。"""
    if not members:
        raise ValueError("集合预报成员不能为空")

    matrix = np.vstack([np.asarray(m["q_sim"], dtype=float) for m in members])
    member_count, n_steps = matrix.shape
    warning_flow = float(business["warning_flow"])
    guarantee_flow = float(business["guarantee_flow"])

    pcts = {
        key: np.percentile(matrix, q, axis=0)
        for key, q in (
            ("p05", 5),
            ("p10", 10),
            ("p25", 25),
            ("p50", 50),
            ("p75", 75),
            ("p90", 90),
            ("p95", 95),
        )
    }
    means = np.mean(matrix, axis=0)
    mins = np.min(matrix, axis=0)
    maxs = np.max(matrix, axis=0)

    peaks = np.max(matrix, axis=1)
    exceed_warning = float(np.mean(peaks >= warning_flow))
    exceed_guarantee = float(np.mean(peaks >= guarantee_flow))

    obs_coverage_90: float | None = None
    p50_dc: float | None = None
    p50_rmse: float | None = None
    obs_arr: np.ndarray | None = None
    if q_obs is not None:
        obs_arr = np.asarray(
            [math.nan if v is None else float(v) for v in q_obs], dtype=float
        )
        valid = np.isfinite(obs_arr)
        if np.any(valid):
            inside = (obs_arr[valid] >= pcts["p05"][valid]) & (
                obs_arr[valid] <= pcts["p95"][valid]
            )
            obs_coverage_90 = float(np.mean(inside))
        if int(np.sum(valid)) >= 2:
            p50_dc = float(dc_coefficient(obs_arr[valid], pcts["p50"][valid]))
            p50_rmse = float(rmse(obs_arr[valid], pcts["p50"][valid]))

    bands: list[dict[str, Any]] = []
    for t in range(n_steps):
        row: dict[str, Any] = {
            "step": t,
            "p05": float(pcts["p05"][t]),
            "p10": float(pcts["p10"][t]),
            "p25": float(pcts["p25"][t]),
            "p50": float(pcts["p50"][t]),
            "p75": float(pcts["p75"][t]),
            "p90": float(pcts["p90"][t]),
            "p95": float(pcts["p95"][t]),
            "mean": float(means[t]),
            "min": float(mins[t]),
            "max": float(maxs[t]),
        }
        if obs_arr is not None:
            row["q_obs"] = None if math.isnan(obs_arr[t]) else float(obs_arr[t])
        bands.append(row)

    return {
        "member_count": member_count,
        "risk": {
            "warning_flow": warning_flow,
            "guarantee_flow": guarantee_flow,
            "exceed_warning_prob": exceed_warning,
            "exceed_guarantee_prob": exceed_guarantee,
            "peak_min": float(np.min(peaks)),
            "peak_p50": float(np.percentile(peaks, 50)),
            "peak_max": float(np.max(peaks)),
            "obs_coverage_90": obs_coverage_90,
            "p50_dc": p50_dc,
            "p50_rmse": p50_rmse,
        },
        "bands": bands,
    }
