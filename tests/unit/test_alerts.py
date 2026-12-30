"""防汛特征值越限判定：阈值只取配置，分级就高不就低。"""
from __future__ import annotations

import pytest

from src.core.config import load_basin_config
from src.service.alerts import threshold_alerts


@pytest.fixture(scope="module")
def business() -> dict[str, float]:
    """返回 basin.yaml 中的业务阈值（警戒 500、保证 900）。"""
    return load_basin_config()["business"]


@pytest.mark.parametrize(
    ("peak", "expected_level", "expected_threshold"),
    [
        (950.0, "P0", 900.0),
        (900.0, "P0", 900.0),
        (620.5, "P1", 500.0),
        (500.0, "P1", 500.0),
        (120.0, None, None),
    ],
)
def test_threshold_levels(business, peak, expected_level, expected_threshold):
    """（输入数据：洪峰 950/900/620.5/500/120 m³/s 与配置阈值；
    预期结果：按就高不就低给出 P0/P1/P1/P1/无告警）"""
    alerts = threshold_alerts(peak, business)
    if expected_level is None:
        assert alerts == []
        return
    assert len(alerts) == 1
    assert alerts[0]["level"] == expected_level
    assert alerts[0]["threshold"] == expected_threshold
    assert alerts[0]["value"] == pytest.approx(peak)
    assert alerts[0]["type"] == "threshold"
