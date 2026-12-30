"""预报输入装配：优先取质控入库的 ``events`` 表，缺失时回落原始 CSV 并现场质控。

这是 M1（接入与质控）与 M2（预报流水线）之间唯一的连接点：预报不再直接读
数据包 CSV，而是消费质控后的行；只有在库里没有该场次时才读原始文件，并且
同样经过严格质控，避免脏数据静默进入模型。
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from ..core.config import event_path, load_mechanics_config
from ..ingestion.qc import validate_event
from ..ingestion.reader import read_event_csv

DB_COLUMNS: tuple[str, ...] = (
    "时间",
    "面雨量P(mm)",
    "蒸发皿EM(mm)",
    "实测流量Q(m3/s)",
    "quality_flag",
)

SOURCE_DB = "events 表（已质控入库）"
SOURCE_CSV = "原始 CSV 经严格质控"


def _frame_from_rows(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """把 ``events`` 行还原成与 CSV 同名的数据帧，保持入库时的行序。"""
    frame = pd.DataFrame(
        {
            "时间": [row.get("timestamp") for row in rows],
            "面雨量P(mm)": [row.get("areal_p") for row in rows],
            "蒸发皿EM(mm)": [row.get("em") for row in rows],
            "实测流量Q(m3/s)": [row.get("q_obs") for row in rows],
            "quality_flag": [row.get("quality_flag") for row in rows],
        }
    )
    frame["时间"] = pd.to_datetime(frame["时间"], errors="coerce")
    return frame


def check_frame_series(frame: pd.DataFrame) -> None:
    """校验时间轴与必需列的完整性；不合格直接抛 ValueError（由 API 映射 400）。

    入库侧已做过同类校验，这里再查一遍是因为 ``events`` 表可能残留历史导入
    结果（例如旧版本按行追加造成的断档），宁可报错也不能让模型跑出一份
    静默错误的过程线。
    """
    if frame.empty:
        raise ValueError("场次数据为空，无法预报")
    if frame["时间"].isna().any():
        raise ValueError("场次数据存在无法解析的时间，请重新摄取该场次")
    stamps = frame["时间"].tolist()
    for pos in range(1, len(stamps)):
        gap_h = (stamps[pos] - stamps[pos - 1]).total_seconds() / 3600.0
        if abs(gap_h - 6.0) > 1e-6:
            raise ValueError(
                f"第 {pos + 1} 行与上一时段间隔 {gap_h:g} 小时，应为 6 小时；"
                "请重新摄取该场次以覆盖残缺数据"
            )
    for column in ("面雨量P(mm)", "蒸发皿EM(mm)"):
        if pd.to_numeric(frame[column], errors="coerce").isna().any():
            raise ValueError(f"{column} 存在空值或缺测标记，请重新摄取该场次")


def load_event_frame(
    event_id: str,
    cfg: dict[str, Any],
    repo: Any,
) -> tuple[pd.DataFrame, str]:
    """返回 ``(输入数据帧, 数据来源说明)``。

    来源说明会写进快照 manifest，签发与重放时能区分"用的是入库数据还是
    现场质控的原始 CSV"。
    """
    rows = repo.get_event_rows(event_id)
    if rows:
        frame = _frame_from_rows(rows)
        check_frame_series(frame)
        return frame, SOURCE_DB

    raw = read_event_csv(event_path(event_id, cfg))
    clean, _issues, _raw = validate_event(raw, strict=True, cfg=load_mechanics_config())
    check_frame_series(clean)
    return clean, SOURCE_CSV
