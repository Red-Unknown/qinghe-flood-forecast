"""事件洪水 CSV 的结构化读取（UTF-8 BOM 兼容、保持原始行序）。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

REQUIRED_COLUMNS: tuple[str, ...] = (
    "时间",
    "P_青岭(mm)",
    "P_石林(mm)",
    "P_溪口(mm)",
    "P_龙潭(mm)",
    "P_白沙(mm)",
    "P_梅溪(mm)",
    "面雨量P(mm)",
    "蒸发皿EM(mm)",
    "实测流量Q(m3/s)",
)


def read_event_csv(path: str | Path, encoding: str = "utf-8-sig") -> pd.DataFrame:
    """读取一场洪水的观测 CSV。

    结构检查（缺列、时间不可解析）视为致命错误，直接抛 ValueError；
    单元格级的脏数据由 :func:`src.ingestion.qc.validate_event` 负责报告。
    返回的行序与 CSV 中的顺序完全一致，不做排序或去重。
    """
    df = pd.read_csv(path, encoding=encoding)
    missing_cols = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing_cols:
        raise ValueError(f"文件缺少必需的数据列: {missing_cols}")
    try:
        df["时间"] = pd.to_datetime(df["时间"])
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"时间列无法解析: {exc}") from exc
    return df
