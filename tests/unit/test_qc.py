"""数据质控：四类 CSV 的问题类型/行数/插补标记与泰森面雨量交叉核对。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from src.core.config import load_basin_config
from src.ingestion.qc import quality_summary, validate_event
from src.ingestion.reader import read_event_csv
from src.ingestion.thiessen import areal_rainfall

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def _load(name: str):
    return read_event_csv(DATA_DIR / f"event1_{name}.csv")


def _types(issues) -> set[str]:
    return {issue["type"] for issue in issues}


def test_normal_event_has_no_issues():
    """（输入数据：tests/data/event1_正常.csv 共 40 行；
    预期结果：0 条问题、clean 40 行、无插补标记、raw 帧不变）"""
    frame = _load("正常")
    clean, issues, raw = validate_event(frame, strict=False)
    assert issues == []
    assert len(clean) == 40
    assert int((clean["quality_flag"] == 1).sum()) == 0
    assert raw is frame


def test_missing_event_is_interpolated():
    """（输入数据：tests/data/event1_缺测.csv 含 2 处空值/缺测标记；
    预期结果：检出 2 条 missing、clean 40 行且插补标记数为 2）"""
    frame = _load("缺测")
    clean, issues, raw = validate_event(frame, strict=False)
    assert "missing" in _types(issues)
    assert sum(issue["type"] == "missing" for issue in issues) == 2
    assert len(clean) == 40
    assert int((clean["quality_flag"] == 1).sum()) == 2
    assert quality_summary(clean, issues)["interpolated_rows"] == 2
    assert raw is frame

    strict_clean, strict_issues, _ = validate_event(frame, strict=True)
    assert strict_issues == []
    assert len(strict_clean) == 40


def test_negative_event_is_rejected():
    """（输入数据：tests/data/event1_负值.csv 含 1 处负雨量；
    预期结果：检出 negative 类型、clean 剔除该行后为 39 行、严格模式抛 ValueError）"""
    frame = _load("负值")
    clean, issues, raw = validate_event(frame, strict=False)
    assert "negative" in _types(issues)
    assert len(clean) == 39
    assert raw is frame
    with pytest.raises(ValueError, match="数据校验未通过"):
        validate_event(frame, strict=True)


def test_unordered_event_detects_time_problems():
    """（输入数据：tests/data/event1_乱序.csv 含重复且间隔异常的时间列；
    预期结果：检出 unordered/interval（及 duplicate）、clean 剔除 2 行后为 38 行）"""
    frame = _load("乱序")
    clean, issues, raw = validate_event(frame, strict=False)
    assert {"unordered", "interval"} <= _types(issues)
    assert len(clean) == 38
    assert raw is frame
    with pytest.raises(ValueError, match="数据校验未通过"):
        validate_event(frame, strict=True)


def test_areal_rainfall_matches_given_column_within_atol():
    """（输入数据：正常场次 40 行站点雨量与 basin.yaml 泰森权重；
    预期结果：重算面雨量与给定列逐行偏差不超过 0.2 mm）"""
    frame = _load("正常")
    recomputed = areal_rainfall(frame, cfg=load_basin_config())
    given = frame["面雨量P(mm)"].to_numpy(float)
    assert np.allclose(recomputed.to_numpy(float), given, atol=0.2, rtol=0.0)
