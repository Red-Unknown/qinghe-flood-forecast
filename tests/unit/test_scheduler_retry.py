"""定时巡检语义：补跑残留的 queued 预报必须复用原编号，不得重复建单。"""
from __future__ import annotations

from src.service import scheduler


def test_scan_queued_reuses_original_forecast_id(isolated_repo):
    """（输入数据：库中一条 queued 残留预报与一个激活方案；
    预期结果：巡检后预报总数为 1，原编号状态变为 success，不新增记录）"""
    isolated_repo.save_scheme(
        "s1",
        "xaj-v2-linear-reservoir",
        "params/qinghe/calib-v1.yaml",
        "configs/basin.yaml",
        active=True,
    )
    isolated_repo.create_forecast(
        "event1-LEFTOVER",
        "event1",
        "s1",
        "xaj-v2-linear-reservoir",
        "params/qinghe/calib-v1.yaml",
        status="queued",
    )

    scheduler._scan_queued()

    rows, total = isolated_repo.list_forecasts()
    assert total == 1
    assert [row["forecast_id"] for row in rows] == ["event1-LEFTOVER"]
    assert isolated_repo.get_forecast("event1-LEFTOVER")["status"] == "success"


def test_scan_queued_is_idempotent(isolated_repo):
    """（输入数据：同一库连续两轮巡检；
    预期结果：第二轮没有新的 queued 记录，总数仍为 1）"""
    isolated_repo.save_scheme(
        "s1",
        "xaj-v2-linear-reservoir",
        "params/qinghe/calib-v1.yaml",
        "configs/basin.yaml",
        active=True,
    )
    isolated_repo.create_forecast(
        "event1-LEFTOVER",
        "event1",
        "s1",
        "xaj-v2-linear-reservoir",
        "params/qinghe/calib-v1.yaml",
        status="queued",
    )

    scheduler._scan_queued()
    scheduler._scan_queued()

    _rows, total = isolated_repo.list_forecasts()
    assert total == 1
