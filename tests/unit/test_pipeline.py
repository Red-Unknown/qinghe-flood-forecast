"""预报输入装配：优先消费入库数据，回落 CSV 时严格质控，断档必须报错。"""
from __future__ import annotations

import pytest

from src.core.config import load_basin_config
from src.service.pipeline import SOURCE_CSV, SOURCE_DB, load_event_frame


def _rows(count: int = 40, start: str = "2016-07-01 06:00:00") -> list[dict]:
    """构造 count 行合法入库记录（6 h 等间隔）。"""
    import pandas as pd

    stamps = pd.date_range(start=start, periods=count, freq="6h")
    return [
        {
            "timestamp": str(stamp),
            "station_rain_json": "{}",
            "areal_p": 2.0,
            "em": 1.5,
            "q_obs": 30.0,
            "thiessen_recalc": 2.0,
            "quality_flag": 0,
        }
        for stamp in stamps
    ]


@pytest.fixture(scope="module")
def cfg() -> dict:
    """返回流域配置（含白名单与 u_conv）。"""
    return load_basin_config()


def test_empty_table_falls_back_to_qualified_csv(isolated_repo, cfg):
    """（输入数据：events 表为空 + event1 原始 CSV；
    预期结果：走 CSV 分支、来源标记为严格质控、40 行且无质量标记列缺失）"""
    frame, source = load_event_frame("event1", cfg, isolated_repo)
    assert source == SOURCE_CSV
    assert len(frame) == 40
    assert frame["时间"].is_monotonic_increasing
    assert frame["面雨量P(mm)"].notna().all()
    assert frame["quality_flag"].eq(0).all()


def test_ingested_rows_take_precedence(isolated_repo, cfg):
    """（输入数据：events 表写入 40 行合成记录；
    预期结果：走入库分支、来源标记为 events 表、行数与数值一致）"""
    isolated_repo.insert_event_rows("event9", _rows(), raw_id=1)
    frame, source = load_event_frame("event9", cfg, isolated_repo)
    assert source == SOURCE_DB
    assert len(frame) == 40
    assert frame["面雨量P(mm)"].iloc[0] == pytest.approx(2.0)
    assert frame["实测流量Q(m3/s)"].iloc[-1] == pytest.approx(30.0)


def test_repeated_ingest_replaces_instead_of_appending(isolated_repo, cfg):
    """（输入数据：同一场次连续两次各写 40 行；
    预期结果：表内仍为 40 行，不出现 80 行的重复时间轴）"""
    isolated_repo.insert_event_rows("event9", _rows(), raw_id=1)
    isolated_repo.insert_event_rows("event9", _rows(), raw_id=2)
    frame, source = load_event_frame("event9", cfg, isolated_repo)
    assert source == SOURCE_DB
    assert len(frame) == 40


def test_time_gap_is_rejected(isolated_repo, cfg):
    """（输入数据：入库记录缺第 5 行导致 12 h 断档；
    预期结果：抛 ValueError 并提示重新摄取，而不是静默跑模型）"""
    rows = _rows()
    del rows[4]
    isolated_repo.insert_event_rows("event9", rows, raw_id=1)
    with pytest.raises(ValueError, match="应为 6 小时"):
        load_event_frame("event9", cfg, isolated_repo)


def test_missing_areal_rainfall_is_rejected(isolated_repo, cfg):
    """（输入数据：入库记录中一行的面雨量为空；
    预期结果：抛 ValueError，避免用 None 参与水量平衡）"""
    rows = _rows()
    rows[10]["areal_p"] = None
    isolated_repo.insert_event_rows("event9", rows, raw_id=1)
    with pytest.raises(ValueError, match="面雨量P"):
        load_event_frame("event9", cfg, isolated_repo)
