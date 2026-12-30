"""盲评 CLI：加载已冻结的参数，计算各场次精度并执行检验场次硬门槛。

本模块是唯一允许读取检验场次的脚本；率定与实验脚本只能经本模块的函数
间接访问检验场次，且不得据其回调参数。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.core.config import PROJECT_ROOT, event_path, load_basin_config, load_params
from src.core.metrics import dc_coefficient, peak_error, peak_time_error, rmse
from src.core.simulate import simulate

DC_GATE = 0.85


def load_event(event_id: str, cfg: dict | None = None) -> dict:
    """按配置白名单解析场次路径并读取降雨、蒸发、实测流量与初始状态。"""
    cfg = cfg or load_basin_config()
    ds = cfg["data_source"]
    index = pd.read_csv(PROJECT_ROOT / ds["root"] / ds["events_index"], encoding=ds["encoding"])
    frame = pd.read_csv(event_path(event_id, cfg), encoding=ds["encoding"])
    row = index.loc[index["场次编号"] == event_id].iloc[0]
    state0 = {
        "WU": float(row["初始WU(mm)"]),
        "WL": float(row["初始WL(mm)"]),
        "WD": float(row["初始WD(mm)"]),
        "S": float(row["初始S(mm)"]),
        "QS": float(row["初始QS(m³/s)"]),
        "QI": float(row["初始QI(m³/s)"]),
        "QG": float(row["初始QG(m³/s)"]),
    }
    return {
        "id": event_id,
        "p": frame["面雨量P(mm)"].to_numpy(float),
        "em": frame["蒸发皿EM(mm)"].to_numpy(float),
        "q": frame["实测流量Q(m3/s)"].to_numpy(float),
        "times": frame["时间"].astype(str).tolist(),
        "state0": state0,
    }


def simulate_event(event_id: str, prm: dict[str, float], cfg: dict | None = None) -> dict:
    """运行单场模拟，返回含实测/模拟序列的字典。"""
    cfg = cfg or load_basin_config()
    event = load_event(event_id, cfg)
    result = simulate(
        event["p"],
        event["em"],
        prm,
        event["state0"],
        u_conv=float(cfg["basin"]["u_conv"]),
        dt_h=float(cfg["basin"]["dt_h"]),
    )
    return {**event, "q_sim": np.asarray(result.Q, float)}


def event_metrics(q_obs: np.ndarray, q_sim: np.ndarray) -> dict[str, float]:
    """计算 DC / RMSE / 峰值相对误差 / 峰现时间误差。"""
    return {
        "dc": round(float(dc_coefficient(q_obs, q_sim)), 6),
        "rmse": round(float(rmse(q_obs, q_sim)), 6),
        "peak_error_pct": round(float(peak_error(q_obs, q_sim)), 6),
        "peak_time_error_steps": round(float(peak_time_error(q_obs, q_sim)), 6),
    }


def evaluate_event(event_id: str, prm: dict[str, float], cfg: dict | None = None) -> dict:
    """返回单场次的四项精度指标。"""
    event = simulate_event(event_id, prm, cfg)
    return event_metrics(event["q"], event["q_sim"])


def score_all(prm: dict[str, float], cfg: dict | None = None) -> dict[str, dict]:
    """按配置中的白名单顺序计算全部场次指标。"""
    cfg = cfg or load_basin_config()
    event_ids = list(cfg["data_source"]["calibration"]) + list(
        cfg["data_source"]["validation"]
    )
    return {event_id: evaluate_event(event_id, prm, cfg) for event_id in event_ids}


def main() -> int:
    cfg = load_basin_config()
    parser = argparse.ArgumentParser(description="率定后一次性盲评")
    parser.add_argument("--event", required=True, help="待盲评的场次编号")
    parser.add_argument("--params", default="params/qinghe/calib-v1.yaml", help="参数 YAML 路径")
    parser.add_argument("--out", default="figures/metrics.json", help="指标 JSON 输出路径")
    args = parser.parse_args()

    params_path = Path(args.params)
    if not params_path.is_absolute():
        params_path = PROJECT_ROOT / params_path
    prm = load_params(params_path)
    scores = score_all(prm, cfg)

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "params_sha256": hashlib.sha256(params_path.read_bytes()).hexdigest(),
        "events": scores,
    }
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print("=== 各场次精度 ===")
    for event_id, metrics in scores.items():
        print(
            f"  {event_id}: DC={metrics['dc']:.6f}  RMSE={metrics['rmse']:.6f}  "
            f"峰值误差={metrics['peak_error_pct']:+.3f}%  "
            f"峰现时差={metrics['peak_time_error_steps']:+.0f} 步"
        )
    print(f"指标已写入 {out_path.relative_to(PROJECT_ROOT)}")

    if args.event in set(cfg["data_source"]["validation"]):
        dc = scores[args.event]["dc"]
        if dc < DC_GATE:
            print(f"FAIL: {args.event} DC={dc:.6f} < 0.85")
            return 1
        print(f"PASS: {args.event} DC={dc:.6f} >= 0.85")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
