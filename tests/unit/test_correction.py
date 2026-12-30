"""O1 实时滚动校正纯函数单元测试。"""
from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from src.core.config import event_path, load_basin_config, load_params
from src.core.correction import simulate_rolling_correction
from src.core.simulate import simulate
from src.service.replay_core import load_state0


def _load_event2():
    cfg = load_basin_config()
    df = pd.read_csv(event_path("event2", cfg), encoding=cfg["data_source"]["encoding"])
    return (
        df["面雨量P(mm)"].to_numpy(float),
        df["蒸发皿EM(mm)"].to_numpy(float),
        df["实测流量Q(m3/s)"].to_numpy(float),
        load_state0("event2", cfg),
        float(cfg["basin"]["u_conv"]),
        float(cfg["basin"]["dt_h"]),
    )


def test_correction_does_not_mutate_inputs(params, state0):
    p = [2.0] * 10
    em = [1.0] * 10
    q_obs = [10.0 + i for i in range(10)]
    before_prm = copy.deepcopy(params)
    before_state = copy.deepcopy(state0)
    simulate_rolling_correction(p, em, q_obs, params, state0, gain=0.35)
    assert params == before_prm
    assert state0 == before_state


def test_correction_zero_gain_matches_open_loop():
    p, em, q_obs, st0, u_conv, dt_h = _load_event2()
    prm = load_params("params/qinghe/calib-v1.yaml")
    open_q = np.asarray(simulate(p, em, prm, st0, u_conv=u_conv, dt_h=dt_h).Q)
    out = simulate_rolling_correction(
        p, em, q_obs, prm, st0, gain=0.0, u_conv=u_conv, dt_h=dt_h
    )
    assert np.array_equal(out["q_open"], open_q)
    assert np.array_equal(out["q_corr"], open_q)
    assert out["improvement"]["delta_rmse"] == pytest.approx(0.0)


def test_correction_is_strictly_causal():
    p, em, q_obs, st0, u_conv, dt_h = _load_event2()
    prm = load_params("params/qinghe/initial.yaml")
    q_future_tampered = q_obs.copy()
    q_future_tampered[20:] = q_future_tampered[20:] + 500.0

    base = simulate_rolling_correction(
        p, em, q_obs, prm, st0, gain=0.35, u_conv=u_conv, dt_h=dt_h
    )
    tampered = simulate_rolling_correction(
        p, em, q_future_tampered, prm, st0, gain=0.35, u_conv=u_conv, dt_h=dt_h
    )
    # 篡改 t>=20 的实测值，不得影响 t<=20 的任何一步因果预报
    assert np.allclose(base["q_corr"][:21], tampered["q_corr"][:21], atol=1e-12)


def test_correction_improves_initial_params_accuracy():
    p, em, q_obs, st0, u_conv, dt_h = _load_event2()
    prm = load_params("params/qinghe/initial.yaml")
    out = simulate_rolling_correction(
        p, em, q_obs, prm, st0, gain=0.35, u_conv=u_conv, dt_h=dt_h
    )
    assert out["metrics_corrected"]["rmse"] < out["metrics_open"]["rmse"]
    assert out["metrics_corrected"]["dc"] > out["metrics_open"]["dc"]
    assert out["improvement"]["rmse_reduction_pct"] > 0.0


def test_correction_rejects_invalid_gain(params, state0):
    with pytest.raises(ValueError, match="gain"):
        simulate_rolling_correction([1.0] * 4, [0.5] * 4, [5.0] * 4, params, state0, gain=1.5)
