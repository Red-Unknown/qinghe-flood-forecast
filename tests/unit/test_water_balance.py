"""水量平衡断言：逐时段守恒、整场闭合、零雨/暴雨边界、截断告警与 dt_h 注入。"""
from __future__ import annotations

import importlib
from pathlib import Path

import numpy as np
import pytest

from src.core.config import load_basin_config
from src.core.simulate import simulate
from src.core.split_sources import split_sources
from src.core.water_balance import check_soil_balance
from src.ingestion.reader import read_event_csv
from src.service.replay_core import load_state0, simulation_options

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


@pytest.mark.parametrize("event_id", ["event1", "event2", "event3", "event4"])
def test_event_closure_holds_on_every_event(event_id, params):
    """（输入数据：四场洪水实际序列与率定参数；
    预期结果：整场闭合残差 |residual| < 1e-6·ΣP，且入流、出流、两端状态量级自洽）"""
    cfg = load_basin_config()
    ds = cfg["data_source"]
    frame = read_event_csv(ROOT / ds["root"] / ds["events_dir"] / f"{event_id}.csv")
    p = frame["面雨量P(mm)"].to_numpy(float)
    em = frame["蒸发皿EM(mm)"].to_numpy(float)
    result = simulate(
        p, em, params, load_state0(event_id, cfg), **simulation_options(None, cfg)
    )

    closure = result.closure
    assert closure is not None
    assert abs(closure.residual) < 1e-6 * max(float(p.sum()), 1.0)
    assert closure.inflow > 0.0
    assert closure.runoff > 0.0
    assert 0.0 <= closure.rim_bypass < closure.inflow
    assert closure.trunc_soil >= 0.0
    assert closure.trunc_free >= 0.0


def test_event_closure_detects_source_split_leak(params, state0, monkeypatch):
    """（输入数据：把三水源出流整体乘 0.99 模拟"划分环节漏水"；
    预期结果：整场闭合断言被触发（AssertionError））"""
    sim_module = importlib.import_module("src.core.simulate")
    real_split = sim_module.split_sources

    def leaky_split(*args, **kwargs):
        rs, ri, rg, s1 = real_split(*args, **kwargs)
        return rs * 0.99, ri * 0.99, rg * 0.99, s1

    monkeypatch.setattr(sim_module, "split_sources", leaky_split)
    p, em = _real_event()
    with pytest.raises(AssertionError, match="整场水量不闭合"):
        simulate(p, em, params, state0, **simulation_options(None, load_basin_config()))


def test_event_closure_detects_lost_freewater_state(state0, monkeypatch):
    """（输入数据：初始参数（SM=35、初始 S=25，整场 ΔS≠0）下自由水蓄量不跨时段更新；
    预期结果：整场闭合断言被触发，暴露状态丢失——率定参数下 S 首末都等于 SM，
    ΔS=0 会让这类错误隐形，所以本用例刻意选初始参数集）"""
    from src.core.config import load_params

    sim_module = importlib.import_module("src.core.simulate")
    real_split = sim_module.split_sources

    def frozen_split(r_perm, fr, s0, prm, **kwargs):
        rs, ri, rg, _ = real_split(r_perm, fr, s0, prm, **kwargs)
        return rs, ri, rg, s0

    monkeypatch.setattr(sim_module, "split_sources", frozen_split)
    p, em = _real_event()
    initial = load_params("params/qinghe/initial.yaml")
    with pytest.raises(AssertionError, match="整场水量不闭合"):
        simulate(p, em, initial, state0, **simulation_options(None, load_basin_config()))


def test_simulate_injects_dt_h(params, state0):
    """（输入数据：同一场次以 dt_h=6（配置值）与 dt_h=12 各算一次；
    预期结果：6 h 与默认值逐值相同，12 h 因马斯京根系数改变而结果不同）"""
    p, em = _real_event()
    base = simulate(p, em, params, state0)
    same = simulate(p, em, params, state0, dt_h=6.0)
    assert np.array_equal(base.Q, same.Q)
    other = simulate(p, em, params, state0, dt_h=12.0)
    assert not np.allclose(base.Q, other.Q)
