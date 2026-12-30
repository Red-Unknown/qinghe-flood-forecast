"""集合预报服务（O3）：加载 15 个降雨情景、多线程并行演算、结果固化与查询。"""
from __future__ import annotations

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..core.config import load_basin_config, load_mechanics_config, load_params
from ..core.ensemble import shift_and_scale_rain, summarize_ensemble
from ..core.simulate import simulate
from . import forecast, replay_core
from .pipeline import load_event_frame
from .replay_core import LazyRepository, canonical_json, utc8_now

repo = LazyRepository()


def load_ensemble_scenarios(basin_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """从数据包读取集合预报情景 CSV。"""
    ds = basin_cfg["data_source"]
    rel = ds.get("ensemble_scenarios", "集合预报情景.csv")
    path = replay_core.resolve_path(Path(ds["root"]) / rel)
    df = pd.read_csv(path, encoding=ds.get("encoding", "utf-8-sig"))
    scenarios: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        scenarios.append(
            {
                "scenario_id": str(row["情景编号"]),
                "base_event_id": str(row["基准场次"]),
                "rain_scale": float(row["降雨缩放系数"]),
                "shift_steps": int(row["雨型时移(时段)"]),
                "description": str(row.get("说明", "")),
            }
        )
    if not scenarios:
        raise ValueError(f"集合预报情景文件为空: {path}")
    return scenarios


def _run_member(
    scenario: dict[str, Any],
    base_p: np.ndarray,
    base_em: np.ndarray,
    prm: dict[str, float],
    state0: dict[str, float],
    sim_opts: dict[str, float],
    warning_flow: float,
    guarantee_flow: float,
) -> dict[str, Any]:
    rain = shift_and_scale_rain(base_p, scenario["rain_scale"], scenario["shift_steps"])
    sim_result = simulate(rain, base_em, prm, state0, **sim_opts)
    q_sim = np.asarray(sim_result.Q, dtype=float)
    peak_idx = int(np.argmax(q_sim))
    peak_q = float(q_sim[peak_idx])
    return {
        "scenario_id": scenario["scenario_id"],
        "rain_scale": scenario["rain_scale"],
        "shift_steps": scenario["shift_steps"],
        "total_rain_mm": float(np.sum(rain)),
        "peak_q": peak_q,
        "peak_step": peak_idx,
        "exceed_warning": peak_q >= warning_flow,
        "exceed_guarantee": peak_q >= guarantee_flow,
        "closure_residual": float(sim_result.closure.residual),
        "q_sim": q_sim,
    }


def run_ensemble_forecast(
    scheme_id: str | None = None,
    max_workers: int | None = None,
    operator: str = "system",
) -> dict[str, Any]:
    """并行演算 15 个情景并保存集合预报结果与审计记录。"""
    t0 = time.perf_counter()
    scheme = forecast._resolve_scheme(scheme_id)
    basin_cfg = load_basin_config()
    mech_cfg = load_mechanics_config()
    ens_cfg = mech_cfg.get("ensemble", {})
    workers = int(max_workers or ens_cfg.get("default_max_workers", 4))
    if workers < 1:
        raise ValueError(f"并行线程数 max_workers 必须 >= 1，实际为 {workers}")

    scenarios = load_ensemble_scenarios(basin_cfg)
    base_event_id = scenarios[0]["base_event_id"]
    prm = load_params(scheme["param_version"])
    input_df, input_source = load_event_frame(base_event_id, basin_cfg, repo)
    state0 = replay_core.load_state0(base_event_id, basin_cfg)
    base_p = input_df["面雨量P(mm)"].to_numpy(float)
    base_em = input_df["蒸发皿EM(mm)"].to_numpy(float)
    q_obs = input_df["实测流量Q(m3/s)"].tolist()
    times = [str(t) for t in input_df["时间"]]
    sim_opts = replay_core.simulation_options(mech_cfg, basin_cfg)
    business = basin_cfg["business"]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(
                _run_member,
                sc,
                base_p,
                base_em,
                prm,
                state0,
                sim_opts,
                float(business["warning_flow"]),
                float(business["guarantee_flow"]),
            )
            for sc in scenarios
        ]
        raw_members = [fut.result() for fut in futures]

    summary = summarize_ensemble(raw_members, q_obs, business)
    for idx, band in enumerate(summary["bands"]):
        band["time"] = times[idx] if idx < len(times) else str(idx)

    member_summaries = [
        {k: v for k, v in member.items() if k != "q_sim"} for member in raw_members
    ]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    ensemble_id = f"ens-{base_event_id}-{uuid.uuid4().hex[:8]}"
    created_at = utc8_now()

    payload = {
        "ensemble_id": ensemble_id,
        "base_event_id": base_event_id,
        "input_source": input_source,
        "scheme": dict(scheme),
        "max_workers": workers,
        "elapsed_ms": elapsed_ms,
        "member_count": summary["member_count"],
        "risk": summary["risk"],
        "members": member_summaries,
        "bands": summary["bands"],
        "created_at": created_at,
    }

    snapshot_root = replay_core.resolve_path(mech_cfg["runtime"]["snapshot_root"])
    out_dir = snapshot_root / ensemble_id
    out_dir.mkdir(parents=True, exist_ok=True)
    result_path = out_dir / "result.json"
    result_path.write_text(canonical_json(payload), encoding="utf-8")

    repo.save_ensemble(
        ensemble_id=ensemble_id,
        base_event_id=base_event_id,
        scheme_id=scheme["scheme_id"],
        param_version=scheme["param_version"],
        member_count=summary["member_count"],
        exceed_warning_prob=summary["risk"]["exceed_warning_prob"],
        exceed_guarantee_prob=summary["risk"]["exceed_guarantee_prob"],
        result_path=str(result_path),
        created_at=created_at,
    )
    repo.append_audit(
        ts=created_at,
        actor_role="operator",
        operator=operator,
        action="ensemble_forecast",
        target_id=ensemble_id,
        snapshot_id=None,
        signature="",
        detail_json=json.dumps(
            {
                "base_event_id": base_event_id,
                "member_count": summary["member_count"],
                "exceed_warning_prob": summary["risk"]["exceed_warning_prob"],
                "exceed_guarantee_prob": summary["risk"]["exceed_guarantee_prob"],
                "elapsed_ms": elapsed_ms,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
    )
    return payload


def get_ensemble_forecast(ensemble_id: str) -> dict[str, Any] | None:
    """按编号读取集合预报完整结果。"""
    row = repo.get_ensemble(ensemble_id)
    if row is None:
        return None
    result_path = Path(row["result_path"])
    if not result_path.is_file():
        return None
    return json.loads(result_path.read_text(encoding="utf-8"))


def list_ensemble_forecasts(limit: int = 20) -> list[dict[str, Any]]:
    """列出历史集合预报记录。"""
    return repo.list_ensembles(limit=limit)
