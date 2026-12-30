"""独立部署的新安江模型计算服务（FastAPI，默认端口 8001）。

仅暴露纯计算接口 ``POST /simulate`` 与 ``GET /health``，不连接数据库、
不感知 Web 工作台或签发审计状态。
"""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any

import numpy as np
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from src.core.config import load_basin_config, load_params
from src.core.simulate import simulate

MODEL_VERSION = "xaj-v2-linear-reservoir"

app = FastAPI(title="青河流域新安江模型计算服务", version="1.0.0")


class SimulateRequest(BaseModel):
    """正向模拟计算请求。"""

    model_config = ConfigDict(extra="forbid")

    P: list[float] = Field(..., min_length=1, description="面雨量序列 (mm)")
    EM: list[float] = Field(..., min_length=1, description="蒸发皿蒸发量序列 (mm)")
    state0: dict[str, float] = Field(..., description="七个初始状态变量")
    param_version: str = Field(..., min_length=1, description="参数 YAML 路径")
    u_conv: float | None = Field(default=None, description="流量换算系数")
    dt_h: float | None = Field(default=None, description="时段长 (h)")
    tol: float = Field(default=1e-6, gt=0.0, description="水量平衡相对容差")
    floor: float = Field(default=1.0, gt=0.0, description="水量平衡误差下限 (mm)")


def _serialize_item(item: Any) -> Any:
    if is_dataclass(item):
        return asdict(item)
    return dict(item) if isinstance(item, dict) else item


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    """模型服务健康探活。"""
    return {
        "status": "ok",
        "service": "xaj-model-service",
        "model_version": MODEL_VERSION,
    }


@app.post("/simulate", tags=["simulate"])
def run_simulate(payload: SimulateRequest) -> dict[str, Any]:
    """运行一次新安江模型正向模拟。"""
    if len(payload.P) != len(payload.EM):
        raise HTTPException(status_code=400, detail="P 与 EM 序列长度必须一致")
    try:
        prm = load_params(payload.param_version)
        basin_cfg = load_basin_config()
        u_conv = (
            float(basin_cfg["basin"]["u_conv"])
            if payload.u_conv is None
            else float(payload.u_conv)
        )
        dt_h = (
            float(basin_cfg["basin"]["dt_h"])
            if payload.dt_h is None
            else float(payload.dt_h)
        )
        res = simulate(
            np.asarray(payload.P, dtype=float),
            np.asarray(payload.EM, dtype=float),
            prm,
            payload.state0,
            u_conv=u_conv,
            dt_h=dt_h,
            tol=payload.tol,
            floor=payload.floor,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "model_version": MODEL_VERSION,
        "Q": [float(v) for v in res.Q],
        "Q_in": [float(v) for v in res.Q_in],
        "state_end": {k: float(v) for k, v in res.state_end.items()},
        "warnings": [_serialize_item(w) for w in res.warnings],
        "closure": _serialize_item(res.closure),
    }
