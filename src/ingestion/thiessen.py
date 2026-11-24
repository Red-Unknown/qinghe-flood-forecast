"""泰森多边形面雨量重算（权重来自只读配置 configs/basin.yaml）。"""
from __future__ import annotations

from typing import Any

import pandas as pd

from ..core.config import load_basin_config


def _resolve_weights(cfg: dict[str, Any] | None) -> dict[str, float]:
    if isinstance(cfg, dict):
        basin = cfg.get("basin")
        if isinstance(basin, dict) and basin.get("thiessen_weights") is not None:
            raw = basin["thiessen_weights"]
            return {str(name): float(weight) for name, weight in raw.items()}
    basin = load_basin_config()["basin"]
    return {str(name): float(weight) for name, weight in basin["thiessen_weights"].items()}


def areal_rainfall(
    df: pd.DataFrame,
    weights: dict[str, float] | None = None,
    cfg: dict[str, Any] | None = None,
) -> pd.Series:
    """按站点权重重算面雨量，站点顺序严格取权重字典的插入顺序。

    站点名 ``青岭`` 对应数据列 ``P_青岭(mm)``。权重之和必须为 1，
    否则视为配置错误并抛 ValueError。
    """
    resolved = (
        {str(name): float(weight) for name, weight in weights.items()}
        if weights is not None
        else _resolve_weights(cfg)
    )
    if not resolved:
        raise ValueError("泰森权重不能为空")
    total = sum(resolved.values())
    if abs(total - 1.0) > 1e-9:
        raise ValueError(f"泰森权重之和必须为 1，实际为 {total}")

    expected = [f"P_{name}(mm)" for name in resolved]
    missing_cols = [col for col in expected if col not in df.columns]
    if missing_cols:
        raise ValueError(f"缺少泰森站点雨量列: {missing_cols}")

    result = pd.Series(0.0, index=df.index, dtype="float64")
    for name, weight in resolved.items():
        result = result + pd.to_numeric(df[f"P_{name}(mm)"], errors="coerce") * weight
    return result
