"""服务层共享内部工具：仓储惰性入口、时间/哈希、初始状态与快照签名。

本模块只提供纯工具函数与可替换的仓储代理，各服务模块自行持有 ``repo``
变量，便于测试整体替换为临时 Repository 实例。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from collections.abc import Sequence
from dataclasses import asdict, is_dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..core.config import PROJECT_ROOT, load_basin_config, load_mechanics_config
from ..repository.db import open_repository

UTC8 = timezone(timedelta(hours=8))

_thread_local = threading.local()


class LazyRepository:
    """按需打开仓储；每线程独立连接（sqlite3 连接不可跨线程复用）。

    测试可整体替换服务模块中的 ``repo`` 变量为临时 Repository 实例。
    """

    def __getattr__(self, name: str) -> Any:
        repo = getattr(_thread_local, "repo", None)
        if repo is None:
            repo = open_repository()
            _thread_local.repo = repo
        return getattr(repo, name)


def utc8_now() -> str:
    """带 UTC+8 偏移的 ISO 8601 时间戳。"""
    return datetime.now(UTC8).isoformat()


def resolve_path(path: str | Path) -> Path:
    """相对路径一律按项目根目录解析。"""
    candidate = Path(path)
    return candidate if candidate.is_absolute() else PROJECT_ROOT / candidate


def sha256_file(path: str | Path) -> str:
    """计算文件的字节级 SHA-256。"""
    return hashlib.sha256(resolve_path(path).read_bytes()).hexdigest()


def load_state0(event_id: str, cfg: dict[str, Any]) -> dict[str, float]:
    """从 events_index.csv 读取指定场次的七个初始状态变量。"""
    ds = cfg["data_source"]
    index_path = resolve_path(Path(ds["root"]) / ds["events_index"])
    index = pd.read_csv(index_path, encoding=ds.get("encoding", "utf-8-sig"))
    key = "场次编号"
    if key not in index.columns:
        raise ValueError(f"事件索引缺少列 {key}")
    matches = index.loc[index[key] == event_id]
    if matches.empty:
        raise KeyError(f"事件 {event_id} 未出现在事件索引中")
    row = matches.iloc[0]
    return {
        "WU": float(row["初始WU(mm)"]),
        "WL": float(row["初始WL(mm)"]),
        "WD": float(row["初始WD(mm)"]),
        "S": float(row["初始S(mm)"]),
        "QS": float(row["初始QS(m³/s)"]),
        "QI": float(row["初始QI(m³/s)"]),
        "QG": float(row["初始QG(m³/s)"]),
    }


def simulation_options(
    mech_cfg: dict[str, Any] | None = None,
    basin_cfg: dict[str, Any] | None = None,
) -> dict[str, float]:
    """把 mechanics/basin 配置转换为 simulate() 的关键字参数。"""
    mech_cfg = mech_cfg if mech_cfg is not None else load_mechanics_config()
    basin_cfg = basin_cfg if basin_cfg is not None else load_basin_config()
    mechanics = mech_cfg.get("mechanics", {})
    return {
        "u_conv": float(basin_cfg["basin"]["u_conv"]),
        "dt_h": float(basin_cfg["basin"]["dt_h"]),
        "tol": float(mechanics.get("water_balance_tol", 1e-6)),
        "floor": float(mechanics.get("balance_floor", 1.0)),
    }


def warnings_as_dicts(warnings: Sequence[Any]) -> list[dict[str, Any]]:
    """把 dataclass / mapping 形式的告警统一转为普通字典。"""
    return [
        asdict(item) if is_dataclass(item) else dict(item) for item in warnings
    ]


def json_safe(value: Any) -> Any:
    """把 numpy 标量/数组与 Path 归一化为可直接 JSON 序列化的对象。"""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return [json_safe(item) for item in value.tolist()]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    return value


def build_hydrograph(df: pd.DataFrame, q_sim: Sequence[float]) -> list[dict[str, Any]]:
    """按输入行序生成 40 步过程线；缺测实测流量用 None 表示。"""
    observed = df["实测流量Q(m3/s)"]
    return [
        {
            "time": str(stamp),
            "q_sim": float(sim),
            "q_obs": None if pd.isna(obs) else float(obs),
        }
        for stamp, sim, obs in zip(df["时间"], q_sim, observed, strict=True)
    ]


def canonical_json(payload: Any) -> str:
    """确定性 JSON：排序键、保留中文、拒绝 NaN/Inf。"""
    return json.dumps(
        json_safe(payload), sort_keys=True, ensure_ascii=False, allow_nan=False
    )


def sign_key(cfg: dict[str, Any] | None = None) -> bytes:
    """签名密钥：环境变量优先，否则退回 mechanics.yaml 的本地开发密钥。"""
    cfg = cfg if cfg is not None else load_mechanics_config()
    runtime = cfg["runtime"]
    env_name = runtime["sign_key_env"]
    return (os.environ.get(env_name) or runtime["default_sign_key"]).encode("utf-8")


def compute_signature(
    manifest_json: str,
    input_sha256: str,
    result_json: str,
    cfg: dict[str, Any] | None = None,
) -> str:
    """HMAC-SHA256(manifest_json + '|' + input_sha256 + '|' + result_json)。"""
    message = f"{manifest_json}|{input_sha256}|{result_json}".encode()
    return hmac.new(sign_key(cfg), message, hashlib.sha256).hexdigest()


def recompute_signature(
    snapshot_dir: str | Path, cfg: dict[str, Any] | None = None
) -> str:
    """从快照目录中的文件重新计算签名，用于签发与复现校验。"""
    directory = Path(snapshot_dir)
    manifest_json = (directory / "manifest.json").read_text(encoding="utf-8")
    result_json = (directory / "result.json").read_text(encoding="utf-8")
    return compute_signature(manifest_json, sha256_file(directory / "input.csv"), result_json, cfg)


def read_snapshot_result(snapshot_dir: str | Path) -> dict[str, Any]:
    """读取快照 result.json；文件缺失或损坏时返回空字典。"""
    path = Path(snapshot_dir) / "result.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}
