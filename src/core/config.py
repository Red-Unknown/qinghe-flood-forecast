"""配置加载与校验（唯一允许读 YAML 的核心层模块，W-00 冻结契约）。

核心计算函数只接收 Mapping，不感知文件路径。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from .types import PARAM_NAMES  # noqa: E402


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"YAML 顶层必须是映射: {path}")
    return data


def load_basin_config(root: Path | None = None) -> dict[str, Any]:
    root = root or PROJECT_ROOT
    cfg = _read_yaml(root / "configs" / "basin.yaml")
    basin = cfg["basin"]
    weights = basin["thiessen_weights"]
    if not abs(sum(weights.values()) - 1.0) < 1e-9:
        raise ValueError(f"泰森权重之和必须为 1，实际为 {sum(weights.values())}")
    u = basin["area_km2"] / (3.6 * basin["dt_h"])
    if "u_conv" in basin and abs(float(basin["u_conv"]) - u) > 1e-9:
        raise ValueError("u_conv 与 area_km2/dt_h 推导值不一致")
    basin["u_conv"] = u
    events = cfg["data_source"]
    if set(events["calibration"]) & set(events["validation"]):
        raise ValueError("率定与检验事件白名单不得重叠")
    if events["calibration"] != ["event1", "event2", "event3"]:
        raise ValueError("率定白名单必须严格为 event1/event2/event3")
    return cfg


def load_mechanics_config(root: Path | None = None) -> dict[str, Any]:
    root = root or PROJECT_ROOT
    return _read_yaml(root / "configs" / "mechanics.yaml")


def load_params(path: str | Path, root: Path | None = None) -> dict[str, float]:
    """加载参数 YAML，返回 16 参数字典。"""
    root = root or PROJECT_ROOT
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    data = _read_yaml(p)
    prm = {k: float(v) for k, v in data["params"].items()}
    missing = [k for k in PARAM_NAMES if k not in prm]
    if missing:
        raise ValueError(f"参数文件 {p} 缺少: {missing}")
    ranges = data.get("ranges", {})
    for k, (lo, hi) in ranges.items():
        if not (float(lo) <= prm[k] <= float(hi)):
            raise ValueError(f"参数 {k}={prm[k]} 超出范围 [{lo}, {hi}]")
    return prm


def event_path(event_id: str, cfg: dict[str, Any] | None = None,
               root: Path | None = None) -> Path:
    """根据配置白名单解析事件 CSV 路径；未列入白名单的事件一律拒绝。"""
    root = root or PROJECT_ROOT
    cfg = cfg or load_basin_config(root)
    ds = cfg["data_source"]
    allowed = set(ds["calibration"]) | set(ds["validation"])
    if event_id not in allowed:
        raise ValueError(f"事件 {event_id} 不在配置白名单中，拒绝访问")
    return root / ds["root"] / ds["events_dir"] / f"{event_id}.csv"
