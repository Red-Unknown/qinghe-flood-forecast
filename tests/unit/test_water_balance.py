"""水量平衡断言：土壤库逐时段守恒、零雨/暴雨边界、截断告警与自由水守恒。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from src.core.config import load_basin_config
from src.core.simulate import simulate
from src.core.split_sources import split_sources
from src.core.water_balance import check_soil_balance
from src.ingestion.reader import read_event_csv
from src.service.replay_core import simulation_options

ROOT = Path(__file__).resolve().parents[2]


def _real_event() -> tuple[np.ndarray, np.ndarray]:
    cfg = load_basin_config()
    ds = cfg["data_source"]
    path = ROOT / ds["root"] / ds["events_dir"] / "event1.csv"
    frame = read_event_csv(path)
    return (
        frame["面雨量P(mm)"].to_numpy(float),
        frame["蒸发皿EM(mm)"].to_numpy(float),
    )


@pytest.mark.parametrize(
    ("rain", "evap", "scenario"),
    [
        (None, None, "real"),
        (np.zeros(40), np.full(40, 0.797), "zero_rain"),
        (np.full(40, 200.0), np.zeros(40), "storm"),
    ],
    ids=["real", "zero_rain", "storm"],
)
def test_soil_balance_cases(rain, evap, scenario, params, state0):
    """（输入数据：event1 实测序列 / 零雨 P=0 / 极端暴雨 P=200 三种 40 时段序列与率定参数；
    预期结果：40 条平衡记录且逐条残差 <1e-6）"""
    real_p, real_em = _real_event()
    p = real_p if rain is None else rain
    em = real_em if evap is None else evap
    result = simulate(p, em, params, state0, **simulation_options(None, load_basin_config()))

    assert len(result.balances) == 40
    assert all(abs(record.residual) < 1e-6 for record in result.balances)

    if scenario == "zero_rain":
        assert np.all(result.R == 0.0)
        assert result.W[-1] < result.W[0]
    if scenario == "storm":
        wm = params["WUM"] + params["WLM"] + params["WDM"]
        assert np.allclose(result.W, wm, atol=1e-9)
        assert np.any(result.RS_mm > 0.0)


def test_initial_state_clipping_emits_warnings(params, state0):
    """（输入数据：WU/WL/WD/S 全部超过容量上限的初始状态与零降雨序列；
    预期结果：step=0 产生 4 条截断告警且平衡残差仍 <1e-6）"""
    clipped = dict(state0)
    clipped.update({"WU": 1e3, "WL": 1e3, "WD": 1e3, "S": 1e3})
    result = simulate(
        np.zeros(40), np.zeros(40), params, clipped,
        u_conv=92.592592, tol=1e-6, floor=1.0,
    )
    initial = [w for w in result.warnings if w.step == 0 and "初始状态" in w.reason]
    assert {w.variable for w in initial} == {"WU", "WL", "WD", "S"}
    assert all(w.delta < 0.0 for w in initial)
    assert len(result.balances) == 40
    assert all(abs(record.residual) < 1e-6 for record in result.balances)


def test_soil_balance_table_driven():
    """（输入数据：5 组 P/E/R_perm/W_over 组合与配套 W0/trunc_w；
    预期结果：check_soil_balance 返回残差为 0 的 BalanceRecord）"""
    cases = [
        (10.0, 2.0, 3.0, 0.0, 20.0, 0.0),
        (0.0, 1.0, 0.0, 0.0, 20.0, 0.0),
        (200.0, 0.0, 100.0, 0.0, 20.0, 15.0),
        (5.0, 0.0, 2.0, 1.0, 104.0, 1.32),
        (0.0, 3.0, 0.0, 2.0, 106.0, 0.0),
    ]
    for p, e, r_perm, w_over, w0, trunc_w in cases:
        w1_raw = w0 + p - e - r_perm - w_over
        record = check_soil_balance(
            0, p, e, r_perm, w_over, w0, w1_raw, w1_raw - trunc_w, trunc_w, 1e-6, 1.0
        )
        assert abs(record.residual) < 1e-9


def test_freewater_balance_on_split_sources(params):
    """（输入数据：4 组 R_perm/FR/S0 组合（含自由水溢出与下界场景）与率定参数；
    预期结果：split_sources 返回值满足自由水守恒，残差 <1e-6）"""
    sm = params["SM"]
    for r_perm, fr, s0 in ((0.0, 0.0, 10.0), (5.0, 1.0, 5.0),
                           (50.0, 1.0, 25.0), (0.5, 0.5, 0.0)):
        rs, ri, rg, s1 = split_sources(r_perm, fr, s0, params)
        s = min(max(s0, 0.0), sm)
        s_raw = s + r_perm - (rs + ri + rg)
        s_clamped = min(max(s_raw, 0.0), sm)
        trunc_s = min(s_raw - s_clamped, 0.0)
        residual = r_perm - (rs + ri + rg) - (s1 - s) - trunc_s
        assert abs(residual) < 1e-6
