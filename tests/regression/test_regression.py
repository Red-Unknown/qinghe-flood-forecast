"""黄金回归：四场次 DC 不得比基线下降超过 0.01，检验场次 DC >= 0.85。"""
from __future__ import annotations

import pytest

from scripts.baseline import (
    BLIND_DC_GATE,
    DC_TOLERANCE,
    compute_current_metrics,
    evaluate_deltas,
    params_sha256,
    read_golden,
)


@pytest.fixture(scope="module")
def regression_state():
    """（输入数据：当前参数复算的四场次指标与已提交基线；
    预期结果：每个场次 DC 的下降不超过 0.01、检验场次 DC>=0.85、参数指纹一致）"""
    golden = read_golden()
    current = compute_current_metrics()
    rows, failures = evaluate_deltas(current, golden)
    return golden, current, rows, failures


def test_golden_covers_four_events(regression_state):
    """（输入数据：golden.json 的 events 键与当前复算结果；
    预期结果：四场次齐全且一一对应）"""
    golden, current, _, _ = regression_state
    assert set(golden["events"]) == {"event1", "event2", "event3", "event4"}
    assert set(current) == set(golden["events"])


@pytest.mark.parametrize("event_id", ["event1", "event2", "event3", "event4"])
def test_dc_not_below_golden_tolerance(event_id, regression_state):
    """（输入数据：某场次当前 DC 与黄金基线 DC；
    预期结果：当前 DC >= 基线 DC-0.01）"""
    golden, current, _, _ = regression_state
    assert current[event_id]["dc"] >= golden["events"][event_id]["dc"] - DC_TOLERANCE


def test_blind_event_dc_gate(regression_state):
    """（输入数据：检验场次当前 DC；
    预期结果：DC >= 0.85 硬门槛）"""
    _, current, _, _ = regression_state
    assert current["event4"]["dc"] >= BLIND_DC_GATE


def test_params_sha256_matches_golden(regression_state):
    """（输入数据：当前 calib-v1.yaml 字节与 golden.json 指纹；
    预期结果：SHA-256 完全一致）"""
    golden, _, _, _ = regression_state
    assert params_sha256() == golden["params_sha256"]


def test_no_regression_failures(regression_state):
    """（输入数据：共享回归比对逻辑产出的失败清单；
    预期结果：清单为空）"""
    _, _, rows, failures = regression_state
    assert len(rows) == 4
    assert failures == []
