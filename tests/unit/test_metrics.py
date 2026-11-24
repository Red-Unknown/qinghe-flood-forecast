"""精度指标：DC 公式、RMSE、洪峰相对误差与峰现时间误差。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from src.core.config import load_basin_config
from src.core.metrics import dc_coefficient, peak_error, peak_time_error, rmse
from src.core.simulate import simulate
from src.ingestion.reader import read_event_csv
from src.service.replay_core import simulation_options

ROOT = Path(__file__).resolve().parents[2]


def _observed_and_simulated(params, state0):
    cfg = load_basin_config()
    ds = cfg["data_source"]
    path = ROOT / ds["root"] / ds["events_dir"] / "event1.csv"
    frame = read_event_csv(path)
    observed = frame["实测流量Q(m3/s)"].to_numpy(float)
    simulated = simulate(
        frame["面雨量P(mm)"].to_numpy(float),
        frame["蒸发皿EM(mm)"].to_numpy(float),
        params,
        state0,
        **simulation_options(None, cfg),
    ).Q
    return observed, np.asarray(simulated, float)


def test_dc_is_one_for_perfect_match():
    """（输入数据：观测序列 [1,2,3,4] 与完全相同的模拟序列；
    预期结果：dc_coefficient 返回 1.0）"""
    q = [1.0, 2.0, 3.0, 4.0]
    assert dc_coefficient(q, q) == pytest.approx(1.0, abs=1e-12)


def test_dc_matches_reference_formula_on_real_data(params, state0):
    """（输入数据：event1 实测流量与 calib-v1 参数的模拟流量；
    预期结果：DC 与参考公式 1-Σ残差²/Σ离差² 手算值逐位一致）"""
    observed, simulated = _observed_and_simulated(params, state0)
    reference = 1.0 - np.sum((observed - simulated) ** 2) / np.sum(
        (observed - observed.mean()) ** 2
    )
    assert dc_coefficient(observed, simulated) == pytest.approx(reference, abs=1e-12)


def test_rmse_matches_manual_calculation(params, state0):
    """（输入数据：event1 实测流量与模拟流量；
    预期结果：rmse 等于均方误差的平方根手算值）"""
    observed, simulated = _observed_and_simulated(params, state0)
    reference = float(np.sqrt(np.mean((observed - simulated) ** 2)))
    assert rmse(observed, simulated) == pytest.approx(reference, abs=1e-12)


def test_peak_error_matches_manual_calculation(params, state0):
    """（输入数据：event1 实测流量与模拟流量；
    预期结果：peak_error 等于 (模拟洪峰-实测洪峰)/实测洪峰×100 手算值）"""
    observed, simulated = _observed_and_simulated(params, state0)
    reference = (simulated.max() - observed.max()) / observed.max() * 100.0
    assert peak_error(observed, simulated) == pytest.approx(reference, abs=1e-12)


def test_peak_time_error_with_and_without_times(params, state0):
    """（输入数据：event1 实测/模拟流量以及等间隔时间轴；
    预期结果：无 times 返回时段步差，有 times 返回对应时刻差）"""
    observed, simulated = _observed_and_simulated(params, state0)
    steps = peak_time_error(observed, simulated)
    times = np.arange(len(observed), dtype=float) * 6.0
    assert peak_time_error(observed, simulated, times) == pytest.approx(steps * 6.0)
    assert peak_time_error([1.0, 5.0, 2.0], [1.0, 2.0, 9.0]) == 1.0
