"""核心层共享类型契约（W-00 冻结，其他 W 只读）。

所有类型均为纯数据结构，不含任何 I/O。
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

PARAM_NAMES: tuple[str, ...] = (
    "K", "WUM", "WLM", "WDM", "C", "B", "IM",
    "SM", "EX", "KI", "KG", "CS", "CI", "CG", "KE", "X",
)
STATE_NAMES: tuple[str, ...] = ("WU", "WL", "WD", "S", "QS", "QI", "QG")
WATER_STATE_NAMES: tuple[str, ...] = ("WU", "WL", "WD", "S")


@dataclass(frozen=True)
class BalanceRecord:
    """单个时段的土壤水量平衡记录。"""

    step: int
    p: float
    e: float
    r_perm: float
    w_over: float
    w0: float
    w1_raw: float
    w1: float
    trunc_w: float
    residual: float


@dataclass(frozen=True)
class WaterBalanceWarning:
    """状态截断告警（截断是合法行为，单独记账，不吞进守恒残差）。"""

    step: int
    variable: str
    raw: float
    clamped: float
    delta: float
    reason: str


@dataclass
class SimulationResult:
    """simulate() 的返回结果（键访问保持与参考实现兼容）。"""

    Q: Any
    Q_in: Any
    QS: Any
    QI: Any
    QG: Any
    R: Any
    E: Any
    W: Any
    S: Any
    RS_mm: Any
    RI_mm: Any
    RG_mm: Any
    state_end: dict[str, float]
    warnings: list[WaterBalanceWarning] = field(default_factory=list)
    balances: list[BalanceRecord] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """返回与参考 xaj_model.simulate 兼容的字典。"""
        return {
            "Q": self.Q, "Q_in": self.Q_in, "QS": self.QS, "QI": self.QI, "QG": self.QG,
            "R": self.R, "E": self.E, "W": self.W, "S": self.S,
            "RS_mm": self.RS_mm, "RI_mm": self.RI_mm, "RG_mm": self.RG_mm,
            "state_end": dict(self.state_end),
            "warnings": [w.__dict__ for w in self.warnings],
            "balances": [b.__dict__ for b in self.balances],
        }


def check_param_keys(prm: Mapping[str, float]) -> None:
    """校验参数字典包含全部 16 个参数。"""
    missing = [k for k in PARAM_NAMES if k not in prm]
    if missing:
        raise ValueError(f"参数字典缺少参数: {missing}")


def check_state_keys(state: Mapping[str, float]) -> None:
    """校验初始状态包含全部 7 个状态变量。"""
    missing = [k for k in STATE_NAMES if k not in state]
    if missing:
        raise ValueError(f"初始状态缺少变量: {missing}")
