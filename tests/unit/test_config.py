"""配置契约：泰森权重、u_conv 推导、率定白名单与 16 参数加载。"""
from __future__ import annotations

import pytest

from src.core.config import event_path, load_basin_config, load_params
from src.core.types import PARAM_NAMES


def test_thiessen_weights_sum_to_one():
    """（输入数据：configs/basin.yaml 的六个站点泰森权重；
    预期结果：权重之和严格等于 1）"""
    cfg = load_basin_config()
    weights = cfg["basin"]["thiessen_weights"]
    assert len(weights) == 6
    assert sum(weights.values()) == pytest.approx(1.0, abs=1e-9)


def test_u_conv_is_derived_from_area_and_timestep():
    """（输入数据：basin.yaml 面积 2000 km²、时段 6 h；
    预期结果：派生 u_conv≈92.592592）"""
    cfg = load_basin_config()
    assert cfg["basin"]["u_conv"] == pytest.approx(92.592592, abs=1e-6)


def test_calibration_whitelist_is_event1_to_event3():
    """（输入数据：basin.yaml 的 data_source.calibration/validation 白名单；
    预期结果：率定集严格为 event1/event2/event3 且与检验集不重叠）"""
    cfg = load_basin_config()
    ds = cfg["data_source"]
    assert ds["calibration"] == ["event1", "event2", "event3"]
    assert not set(ds["calibration"]) & set(ds["validation"])
    assert event_path("event1", cfg).name == "event1.csv"


def test_load_params_returns_sixteen_named_params():
    """（输入数据：params/qinghe/calib-v1.yaml 的 params 段；
    预期结果：加载出恰好 16 个与 PARAM_NAMES 一致的浮点参数）"""
    prm = load_params("params/qinghe/calib-v1.yaml")
    assert len(prm) == 16
    assert set(prm) == set(PARAM_NAMES)
    assert all(isinstance(value, float) for value in prm.values())


def test_event_path_rejects_non_whitelisted_event():
    """（输入数据：不在配置白名单中的场次编号 event9；
    预期结果：event_path 抛 ValueError 拒绝访问）"""
    with pytest.raises(ValueError, match="白名单"):
        event_path("event9", load_basin_config())
