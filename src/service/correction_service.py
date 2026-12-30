"""实时校正服务（O1）：编排输入加载、初始状态偏差模拟、校正计算与审计留痕。"""
from __future__ import annotations

import json
import uuid
from typing import Any

import pandas as pd

from ..core.config import load_basin_config, load_mechanics_config, load_params
from ..core.correction import simulate_rolling_correction
from . import forecast, replay_core
from .pipeline import load_event_frame
from .replay_core import LazyRepository, utc8_now

repo = LazyRepository()


def run_realtime_correction(
    event_id: str,
    scheme_id: str | None = None,
    gain: float | None = None,
    lead_steps: int = 1,
    state_bias_scale: float = 1.0,
    operator: str = "system",
) -> dict[str, Any]:
    """运行一场洪水的滚动实时校正并返回前后对比结果。"""
    if not (0.0 < state_bias_scale <= 2.0):
        raise ValueError(
            f"初始状态偏差系数 state_bias_scale 必须在 (0, 2.0] 内，实际为 {state_bias_scale}"
        )

    # 与预报服务共享方案解析逻辑（测试中替换 forecast.repo 时同步生效）。
    scheme = forecast._resolve_scheme(scheme_id)
    basin_cfg = load_basin_config()
    mech_cfg = load_mechanics_config()
    rc_cfg = mech_cfg.get("realtime_correction", {})
    effective_gain = float(rc_cfg.get("default_gain", 0.35) if gain is None else gain)
    warmup_steps = int(rc_cfg.get("warmup_steps", 2))
    free_water_weight = float(rc_cfg.get("free_water_weight", 0.15))

    prm = load_params(scheme["param_version"])
    input_df, input_source = load_event_frame(event_id, basin_cfg, repo)
    state0 = replay_core.load_state0(event_id, basin_cfg)
    if state_bias_scale != 1.0:
        for key in ("WU", "WL", "WD", "S"):
            state0[key] = float(state0[key]) * float(state_bias_scale)

    sim_opts = replay_core.simulation_options(mech_cfg, basin_cfg)
    corr_out = simulate_rolling_correction(
        input_df["面雨量P(mm)"].to_numpy(float),
        input_df["蒸发皿EM(mm)"].to_numpy(float),
        input_df["实测流量Q(m3/s)"].tolist(),
        prm,
        state0,
        gain=effective_gain,
        lead_steps=lead_steps,
        warmup_steps=warmup_steps,
        free_water_weight=free_water_weight,
        u_conv=sim_opts["u_conv"],
        dt_h=sim_opts["dt_h"],
        tol=sim_opts["tol"],
        floor=sim_opts["floor"],
    )

    series = [
        {
            "time": str(stamp),
            "areal_p": float(rain),
            "q_obs": None if pd.isna(obs) else float(obs),
            "q_open": float(q_op),
            "q_corr": float(q_co),
        }
        for stamp, rain, obs, q_op, q_co in zip(
            input_df["时间"],
            input_df["面雨量P(mm)"],
            input_df["实测流量Q(m3/s)"],
            corr_out["q_open"],
            corr_out["q_corr"],
            strict=True,
        )
    ]

    run_id = f"corr-{event_id}-{uuid.uuid4().hex[:8]}"
    result = {
        "run_id": run_id,
        "event_id": event_id,
        "scheme": dict(scheme),
        "input_source": input_source,
        "gain": effective_gain,
        "lead_steps": lead_steps,
        "warmup_steps": warmup_steps,
        "state_bias_scale": float(state_bias_scale),
        "metrics_open": corr_out["metrics_open"],
        "metrics_corrected": corr_out["metrics_corrected"],
        "improvement": corr_out["improvement"],
        "series": series,
        "trace": corr_out["trace"],
    }

    repo.append_audit(
        ts=utc8_now(),
        actor_role="operator",
        operator=operator,
        action="realtime_correction",
        target_id=event_id,
        snapshot_id=None,
        signature="",
        detail_json=json.dumps(
            {
                "run_id": run_id,
                "gain": effective_gain,
                "lead_steps": lead_steps,
                "state_bias_scale": float(state_bias_scale),
                "improvement": corr_out["improvement"],
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
    )
    return result
