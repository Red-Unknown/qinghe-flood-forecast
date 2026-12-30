"""事件摄取：归档原始报文、执行质控、把合格行替写入逐时段表。

入库语义分开处理两类数据：
- ``raw_events`` 是原始报文档案，任何一次提交都追加留档（含被拒收的那次），
  由数据库触发器保证只增不改；
- ``events`` 是按场次派生的逐时段表，同一场次重复摄取时整体替换，避免重复
  导入把 40 行写成 80 行、让预报算出一份静默错误的过程线。
"""
from __future__ import annotations

import hashlib
import io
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


def _active_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """剔除插补成功的问题，只保留必须拒收的。"""
    return [issue for issue in issues if not issue.get("repaired")]


def ingest_event(
    event_id: str,
    csv_path: str | None = None,
    strict: bool = True,
    csv_content: str | None = None,
) -> dict[str, Any]:
    """摄取一场洪水数据，返回行数、质量标记分布与质控问题清单。

    支持两种输入：
    - ``csv_path``：服务器本地文件路径；
    - ``csv_content``：直接提交的 CSV 文本（便于 Web 工作台在线演示质控拦截）。

    ``strict=True``（默认）时，除"短时缺测已插补"外任何质控问题都拒绝入表，
    原始报文仍先归档，并在错误信息里给出行号定位；``strict=False`` 供排查
    使用，问题行被剔除、其余行入库。
    """
    if csv_content is not None:
        payload_text = csv_content.lstrip("\ufeff")
        payload_bytes = payload_text.encode("utf-8")
        raw_df = pd.read_csv(io.StringIO(payload_text))
        source_uri = f"inline:{event_id}.csv"
    elif csv_path:
        raw_df = read_event_csv(csv_path)
        payload_bytes = Path(csv_path).read_bytes()
        payload_text = payload_bytes.decode("utf-8-sig")
        source_uri = str(csv_path)
    else:
        raise ValueError("必须提供 csv_path 或 csv_content 其中之一")

    mech_cfg = load_mechanics_config()
    # 始终以 strict=False 运行，先拿到完整问题清单再决定是否拒收；
    # 这样被拒收的报文也能连同 issues_json 一起留档。
    clean_df, issues, _ = validate_event(raw_df, strict=False, cfg=mech_cfg)
    payload_sha256 = hashlib.sha256(payload_bytes).hexdigest()

    quality_flags = [int(value) for value in clean_df["quality_flag"]]
    counts = {0: quality_flags.count(0), 1: quality_flags.count(1)}
    raw_quality_flag = max(quality_flags, default=0)

    raw_id = repo.insert_raw_event(
        event_id,
        source_uri,
        payload_text,
        payload_sha256,
        raw_quality_flag,
        json.dumps(json_safe(issues), ensure_ascii=False, sort_keys=True),
    )

    blocking = _active_issues(issues)
    if strict and blocking:
        raise ValueError(
            f"数据校验未通过，共 {len(blocking)} 处问题（原始报文已留档 raw_id={raw_id}）：\n"
            + "\n".join(issue["message"] for issue in blocking)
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
