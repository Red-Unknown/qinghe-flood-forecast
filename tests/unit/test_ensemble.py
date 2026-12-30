"""O3 集合预报纯函数单元测试。"""
from __future__ import annotations

import numpy as np
import pytest

from src.core.config import event_path, load_basin_config, load_params
from src.core.ensemble import shift_and_scale_rain, summarize_ensemble
from src.service.ensemble_service import load_ensemble_scenarios, run_ensemble_forecast
from src.service.replay_core import load_state0


def test_shift_and_scale_rain_handles_forward_backward_and_overflow():
    series = [1.0, 2.0, 3.0, 4.0]
    assert np.allclose(shift_and_scale_rain(series, 2.0, 0), [2.0, 4.0, 6.0, 8.0])
    assert np.allclose(shift_and_scale_rain(series, 1.0, -2), [3.0, 4.0, 0.0, 0.0])
    assert np.allclose(shift_and_scale_rain(series, 1.0, 2), [0.0, 0.0, 1.0, 2.0])
    assert np.allclose(shift_and_scale_rain(series, 1.5, 10), [0.0, 0.0, 0.0, 0.0])


def test_summarize_ensemble_quantile_monotonicity_and_probs():
    members = [
        {"scenario_id": "m1", "q_sim": [100.0, 400.0, 200.0]},
        {"scenario_id": "m2", "q_sim": [120.0, 600.0, 250.0]},
        {"scenario_id": "m3", "q_sim": [150.0, 950.0, 300.0]},
    ]
    business = {"warning_flow": 500.0, "guarantee_flow": 900.0}
    summary = summarize_ensemble(members, [120.0, 580.0, 260.0], business)
    for band in summary["bands"]:
        assert band["p05"] <= band["p25"] <= band["p50"] <= band["p75"] <= band["p95"]
    assert summary["risk"]["exceed_warning_prob"] == pytest.approx(2 / 3)
    assert summary["risk"]["exceed_guarantee_prob"] == pytest.approx(1 / 3)
    assert summary["risk"]["obs_coverage_90"] == pytest.approx(1.0)


def test_ensemble_service_runs_15_scenarios_in_parallel(isolated_repo):
    del isolated_repo
    cfg = load_basin_config()
    assert len(load_ensemble_scenarios(cfg)) == 15
    assert event_path("event2", cfg).is_file()
    assert load_params("params/qinghe/calib-v1.yaml")["K"] > 0
    assert load_state0("event2", cfg)["WU"] >= 0

    result = run_ensemble_forecast(max_workers=4, operator="pytest")
    assert result["member_count"] == 15
    assert len(result["members"]) == 15
    assert len(result["bands"]) == 40
    assert 0.0 <= result["risk"]["exceed_warning_prob"] <= 1.0
    assert 0.0 <= result["risk"]["exceed_guarantee_prob"] <= 1.0
    assert all(m["closure_residual"] < 1e-4 for m in result["members"])
