"""防汛特征值越限判定（纯函数，阈值只从 basin 配置读取）。

分级按运维手册“就高不就低”：达到保证流量记 P0，仅达到警戒流量记 P1，
未达警戒流量不产生告警。
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_LEVELS: tuple[tuple[str, str, str], ...] = (
    ("guarantee_flow", "P0", "保证流量"),
    ("warning_flow", "P1", "警戒流量"),
)


def threshold_alerts(peak: float, business: Mapping[str, Any]) -> list[dict[str, Any]]:
    """返回本次预报洪峰对应的越限告警；最多一条，取最高级别。"""
    value = float(peak)
    for key, level, label in _LEVELS:
        threshold = float(business[key])
        if value >= threshold:
            return [
                {
                    "type": "threshold",
                    "level": level,
                    "threshold": threshold,
                    "value": value,
                    "reason": (
                        f"预报洪峰 {value:.1f} m³/s 达到{label} {threshold:.0f} m³/s"
                    ),
                }
            ]
    return []
