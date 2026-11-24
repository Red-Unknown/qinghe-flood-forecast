"""事件摄取：读取 CSV、质控插补、泰森重算并写入原始报文与逐时记录。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pandas as pd

from ..core.config import load_basin_config, load_mechanics_config
from ..ingestion.qc import validate_event
from ..ingestion.reader import read_event_csv
from ..ingestion.thiessen import areal_rainfall
from .replay_core import LazyRepository, json_safe

repo = LazyRepository()


def ingest_event(event_id: str, csv_path: str) -> dict[str, Any]:
    """摄取一场洪水数据，返回行数、质量标记分布与质控问题清单。"""
    raw_df = read_event_csv(csv_path)
    clean_df, issues, _ = validate_event(
        raw_df, strict=False, cfg=load_mechanics_config()
    )

    payload_bytes = Path(csv_path).read_bytes()
    payload_text = payload_bytes.decode("utf-8-sig")
    payload_sha256 = hashlib.sha256(payload_bytes).hexdigest()

    quality_flags = [int(value) for value in clean_df["quality_flag"]]
    counts = {0: quality_flags.count(0), 1: quality_flags.count(1)}
    raw_quality_flag = max(quality_flags, default=0)

    raw_id = repo.insert_raw_event(
        event_id,
        str(csv_path),
        payload_text,
        payload_sha256,
        raw_quality_flag,
        json.dumps(json_safe(issues), ensure_ascii=False, sort_keys=True),
    )

    station_columns = [col for col in clean_df.columns if col.startswith("P_")]
    recomputed = areal_rainfall(clean_df, cfg=load_basin_config())
    rows: list[dict[str, Any]] = []
    for position, (_, record) in enumerate(clean_df.iterrows()):
        station_rain = {
            col: None if pd.isna(record[col]) else float(record[col])
            for col in station_columns
        }
        areal = record["面雨量P(mm)"]
        em = record["蒸发皿EM(mm)"]
        q_obs = record["实测流量Q(m3/s)"]
        thiessen = recomputed.iloc[position]
        rows.append(
            {
                "timestamp": str(record["时间"]),
                "station_rain_json": json.dumps(
                    station_rain, ensure_ascii=False, sort_keys=True
                ),
                "areal_p": None if pd.isna(areal) else float(areal),
                "em": None if pd.isna(em) else float(em),
                "q_obs": None if pd.isna(q_obs) else float(q_obs),
                "thiessen_recalc": (
                    None if pd.isna(thiessen) else float(thiessen)
                ),
                "quality_flag": int(record["quality_flag"]),
            }
        )
    inserted = repo.insert_event_rows(event_id, rows, raw_id)

    return {
        "event_id": event_id,
        "rows": inserted,
        "quality_flag": counts,
        "issues": json_safe(issues),
        "raw_id": raw_id,
    }
