"""预报服务：方案解析、正向模拟、精度评定、快照固化与结果读回。"""
from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace
from typing import Any

import httpx
import numpy as np

from ..core.config import load_basin_config, load_mechanics_config, load_params
from ..core.metrics import dc_coefficient, peak_error, peak_time_error, rmse
from ..core.simulate import simulate
from . import replay_core
from .alerts import dispatch_alert_notifications, threshold_alerts
from .pipeline import load_event_frame
from .replay_core import LazyRepository, canonical_json, utc8_now
from .snapshot import create_snapshot

repo = LazyRepository()

_DEFAULT_SCHEME_ID = "calib-v1-default"
_DEFAULT_MODEL_VERSION = "xaj-v2-linear-reservoir"
_DEFAULT_PARAM_VERSION = "params/qinghe/calib-v1.yaml"
_DEFAULT_BASIN_CONFIG = "configs/basin.yaml"


def _resolve_scheme(scheme_id: str | None) -> dict[str, Any]:
    """解析方案；未知抛 KeyError（404），已归档抛 ValueError（400）。"""
    if scheme_id is None:
        active = repo.get_active_scheme()
        if active is not None:
            return dict(active)
        repo.save_scheme(
            _DEFAULT_SCHEME_ID,
            _DEFAULT_MODEL_VERSION,
            _DEFAULT_PARAM_VERSION,
            _DEFAULT_BASIN_CONFIG,
            active=True,
        )
        created = repo.get_active_scheme()
        if created is None:
            raise RuntimeError("默认方案创建后未能激活")
        return dict(created)

    for scheme in repo.list_schemes(include_archived=True):
        if scheme["scheme_id"] == scheme_id:
            if int(scheme.get("archived") or 0) == 1:
                raise ValueError(f"方案已归档，不可用于新预报: {scheme_id}")
            return dict(scheme)
    raise KeyError(f"未知方案: {scheme_id}")


def _run_simulation(
    p_arr: np.ndarray,
    em_arr: np.ndarray,
    prm: dict[str, float],
    param_version: str,
    state0: dict[str, float],
    sim_opts: dict[str, float],
) -> Any:
    """支持本地直调或经 QINGHE_MODEL_SERVICE_URL 调用独立模型服务。"""
    service_url = os.environ.get("QINGHE_MODEL_SERVICE_URL", "").strip()
    if not service_url:
        return simulate(p_arr, em_arr, prm, state0, **sim_opts)

    payload = {
        "P": [float(v) for v in p_arr],
        "EM": [float(v) for v in em_arr],
        "state0": {k: float(v) for k, v in state0.items()},
        "param_version": param_version,
        "u_conv": sim_opts["u_conv"],
        "dt_h": sim_opts["dt_h"],
        "tol": sim_opts["tol"],
        "floor": sim_opts["floor"],
    }
    resp = httpx.post(f"{service_url.rstrip('/')}/simulate", json=payload, timeout=10.0)
    if resp.status_code != 200:
        raise RuntimeError(
            f"模型服务返回异常 HTTP {resp.status_code}: {resp.text[:200]}"
        )
    data = resp.json()
    return SimpleNamespace(
        Q=np.asarray(data["Q"], dtype=float),
        Q_in=np.asarray(data["Q_in"], dtype=float),
        state_end=data.get("state_end", {}),
        warnings=data.get("warnings", []),
        closure=SimpleNamespace(**data["closure"]) if "closure" in data else None,
    )


def _empty_result(
    forecast_id: str, scheme: dict[str, Any], status: str, error: str | None = None
) -> dict[str, Any]:
    return {
        "forecast_id": forecast_id,
        "status": status,
        "dc": None,
        "rmse": None,
        "peak_error": None,
        "time_error": None,
        "hydrograph": [],
        "warnings": [],
        "snapshot_id": None,
        "scheme": dict(scheme),
        "error": error,
    }


def create_forecast(
    event_id: str,
    scheme_id: str | None = None,
    operator: str = "system",
    forecast_id: str | None = None,
) -> dict[str, Any]:
    """创建并完成一场预报；除未知方案外不向外抛异常。

    forecast_id 可选：异步接口预先注册排队任务后传入同一编号，保证返回的
    任务编号与结果编号一致。调用方未传时按规则生成。
    """
    scheme = _resolve_scheme(scheme_id)
    forecast_id = forecast_id or f"{event_id}-{uuid.uuid4().hex[:12]}"
    try:
        # 幂等：异步路径已预置 queued 行时跳过重复插入（主键冲突会污染结果）。
        if repo.get_forecast(forecast_id) is None:
            repo.create_forecast(
                forecast_id,
                event_id,
                scheme["scheme_id"],
                scheme["model_version"],
                scheme["param_version"],
                status="queued",
            )
        basin_cfg = load_basin_config()
        mech_cfg = load_mechanics_config()
        prm = load_params(scheme["param_version"])
        input_df, input_source = load_event_frame(event_id, basin_cfg, repo)
        q_obs = input_df["实测流量Q(m3/s)"].to_numpy(float)
        state0 = replay_core.load_state0(event_id, basin_cfg)
        result = _run_simulation(
            input_df["面雨量P(mm)"].to_numpy(float),
            input_df["蒸发皿EM(mm)"].to_numpy(float),
            prm,
            scheme["param_version"],
            state0,
            replay_core.simulation_options(mech_cfg, basin_cfg),
        )
        q_sim = np.asarray(result.Q, dtype=float)
        metrics = {
            "dc": dc_coefficient(q_obs, q_sim),
            "rmse": rmse(q_obs, q_sim),
            "peak_error": peak_error(q_obs, q_sim),
            "time_error": peak_time_error(q_obs, q_sim),
        }
        warnings = replay_core.warnings_as_dicts(result.warnings)
        # 防汛特征值越限：并入 warnings 供值班端主动发现，快照落盘后再写 alerts 表。
        alerts = threshold_alerts(float(q_sim.max()), basin_cfg["business"])
        warnings = [*alerts, *warnings]
        hydrograph = replay_core.build_hydrograph(input_df, q_sim)

        repo.update_forecast(
            forecast_id,
            status="success",
            finished_at=utc8_now(),
            dc=metrics["dc"],
            rmse=metrics["rmse"],
            peak_error=metrics["peak_error"],
            time_error=metrics["time_error"],
            warnings_json=canonical_json(warnings),
        )
        snapshot_id = create_snapshot(
            forecast_id,
            event_id,
            scheme,
            prm,
            scheme["param_version"],
            input_df,
            state0,
            result,
            metrics,
            warnings,
            operator,
            input_source,
        )
        dispatched_alerts: list[dict[str, Any]] = []
        for alert in alerts:
            alert_id = repo.insert_alert(
                forecast_id, alert["level"], alert["threshold"], alert["value"], utc8_now()
            )
            dispatched_alerts.append({**alert, "alert_id": alert_id})
        if dispatched_alerts:
            dispatch_alert_notifications(
                repo,
                forecast_id,
                event_id,
                dispatched_alerts,
                basin_cfg["business"],
                mech_cfg,
            )
        repo.update_forecast(forecast_id, snapshot_id=snapshot_id)

        return {
            "forecast_id": forecast_id,
            "status": "success",
            "dc": metrics["dc"],
            "rmse": metrics["rmse"],
            "peak_error": metrics["peak_error"],
            "time_error": metrics["time_error"],
            "hydrograph": hydrograph,
            "warnings": warnings,
            "snapshot_id": snapshot_id,
            "scheme": dict(scheme),
            "error": None,
        }
    except Exception as exc:
        # repo.update_forecast 不接受 error 字段，错误信息记入 warnings_json。
        repo.update_forecast(
            forecast_id,
            status="failed",
            finished_at=utc8_now(),
            warnings_json=canonical_json({"error": str(exc)}),
        )
        failed = _empty_result(forecast_id, scheme, "failed", str(exc))
        return failed


def _row_to_contract(row: dict[str, Any]) -> dict[str, Any]:
    """把 forecasts 行（及其快照 result.json）转成冻结契约字典。"""
    payload: dict[str, Any] = {}
    if row.get("snapshot_id"):
        snapshot = repo.get_snapshot(row["forecast_id"])
        if snapshot is not None:
            payload = replay_core.read_snapshot_result(snapshot["dir_path"])

    error = None
    if row.get("status") == "failed":
        try:
            error = json.loads(row.get("warnings_json") or "{}").get("error")
        except (TypeError, ValueError):
            error = None

    scheme = {
        "scheme_id": row.get("scheme_id"),
        "model_version": row.get("model_version"),
        "param_version": row.get("param_version"),
    }
    for candidate in repo.list_schemes(include_archived=True):
        if candidate["scheme_id"] == row.get("scheme_id"):
            scheme = dict(candidate)
            break

    return {
        "forecast_id": row["forecast_id"],
        "status": row["status"],
        "dc": row.get("dc"),
        "rmse": row.get("rmse"),
        "peak_error": row.get("peak_error"),
        "time_error": row.get("time_error"),
        "hydrograph": payload.get("hydrograph", []),
        "warnings": payload.get("warnings", []),
        "snapshot_id": row.get("snapshot_id"),
        "scheme": scheme,
        "error": error,
    }


def get_forecast(forecast_id: str) -> dict[str, Any] | None:
    """按预报编号读回契约字典；不存在返回 None。"""
    row = repo.get_forecast(forecast_id)
    return None if row is None else _row_to_contract(row)


def list_forecasts(
    event_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """分页列出预报，返回 (契约字典列表, 总数)。"""
    rows, total = repo.list_forecasts(
        event_id=event_id, status=status, limit=limit, offset=offset
    )
    return [_row_to_contract(row) for row in rows], int(total)
