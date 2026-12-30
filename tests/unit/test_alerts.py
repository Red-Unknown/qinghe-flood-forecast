"""防汛特征值越限判定：阈值只取配置，分级就高不就低。"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from src.core.config import load_basin_config, load_mechanics_config
from src.service.alerts import (
    dispatch_alert_notifications,
    notify_forecast_alerts,
    threshold_alerts,
)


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


def test_dispatch_notifications_records_inbox_and_webhook_states(isolated_repo, monkeypatch):
    business = load_basin_config()["business"]
    mech = load_mechanics_config()
    alert = {"alert_id": 1, "level": "P1", "threshold": 500.0, "value": 620.0}

    # 未配置 Webhook 时：inbox_log=sent, webhook=skipped
    monkeypatch.delenv("QINGHE_ALERT_WEBHOOK", raising=False)
    r_skip = dispatch_alert_notifications(
        isolated_repo, "fc-1", "event2", [alert], business, mech
    )
    assert [r["status"] for r in r_skip] == ["sent", "skipped"]

    # Webhook 200 成功
    monkeypatch.setattr(
        "src.service.alerts.httpx.post",
        lambda *a, **kw: MagicMock(status_code=200, text="ok"),
    )
    r_ok = dispatch_alert_notifications(
        isolated_repo, "fc-1", "event2", [alert], business, mech,
        webhook_url="https://example.invalid/ok",
    )
    assert [r["status"] for r in r_ok] == ["sent", "sent"]
    assert r_ok[1]["response_code"] == 200

    # Webhook 异常不抛出，记为 failed
    def _boom(*_args, **_kwargs):
        raise RuntimeError("network timeout")

    monkeypatch.setattr("src.service.alerts.httpx.post", _boom)
    r_fail = dispatch_alert_notifications(
        isolated_repo, "fc-1", "event2", [alert], business, mech,
        webhook_url="https://example.invalid/fail",
    )
    assert r_fail[1]["status"] == "failed"
    assert "timeout" in r_fail[1]["error"]


def test_notify_forecast_alerts_error_mapping(isolated_repo):
    with pytest.raises(KeyError):
        notify_forecast_alerts(isolated_repo, "not-exist")

    isolated_repo.create_forecast("fc-no-alert", "event1", "s1", "m1", "p1", status="success")
    with pytest.raises(ValueError, match="未触发超警"):
        notify_forecast_alerts(isolated_repo, "fc-no-alert")
