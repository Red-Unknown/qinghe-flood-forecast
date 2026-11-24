"""生成四场洪水的黄金基线，并提供回归比对逻辑供 pytest 与独立脚本共用。

本脚本属于允许读取检验场次的白名单之一：事件集合取配置中率定/检验白名单
的并集，路径一律经 event_path() 解析。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cli.evaluate import simulate_event  # noqa: E402
from src.core.config import load_basin_config, load_params  # noqa: E402
from src.core.metrics import dc_coefficient, peak_error, peak_time_error, rmse  # noqa: E402

PARAMS_PATH = ROOT / "params" / "qinghe" / "calib-v1.yaml"
GOLDEN_PATH = ROOT / "tests" / "regression" / "golden.json"
DC_TOLERANCE = 0.01
BLIND_DC_GATE = 0.85


def params_sha256() -> str:
    """返回参数文件的字节级 SHA-256。"""
    return hashlib.sha256(PARAMS_PATH.read_bytes()).hexdigest()


def compute_current_metrics(prm: dict[str, float] | None = None,
                            cfg: dict[str, Any] | None = None) -> dict[str, dict[str, float]]:
    """复算白名单并集中每场次的四项指标。"""
    cfg = cfg or load_basin_config()
    prm = prm or load_params(PARAMS_PATH)
    ids = list(cfg["data_source"]["calibration"]) + list(cfg["data_source"]["validation"])
    metrics: dict[str, dict[str, float]] = {}
    for event_id in ids:
        event = simulate_event(event_id, prm, cfg)
        observed, simulated = event["q"], event["q_sim"]
        metrics[event_id] = {
            "dc": float(dc_coefficient(observed, simulated)),
            "rmse": float(rmse(observed, simulated)),
            "peak_error": float(peak_error(observed, simulated)),
            "time_error": float(peak_time_error(observed, simulated)),
        }
    return metrics


def read_golden() -> dict[str, Any]:
    """读取已提交的黄金基线。"""
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def evaluate_deltas(
    current: dict[str, dict[str, float]],
    golden: dict[str, Any],
    check_params: bool = True,
) -> tuple[list[tuple[str, float, float]], list[str]]:
    """比对当前指标与基线，返回 (场次/DC/增量 列表, 失败原因列表)。"""
    rows: list[tuple[str, float, float]] = []
    failures: list[str] = []
    for event_id, baseline in golden["events"].items():
        if event_id not in current:
            failures.append(f"{event_id}: 当前指标缺失")
            continue
        dc = float(current[event_id]["dc"])
        delta = dc - float(baseline["dc"])
        rows.append((event_id, dc, delta))
        if dc < float(baseline["dc"]) - DC_TOLERANCE:
            failures.append(
                f"{event_id}: DC={dc:.6f} 低于基线 {float(baseline['dc']):.6f} "
                f"超过 {DC_TOLERANCE}"
            )
        if event_id == "event4" and dc < BLIND_DC_GATE:
            failures.append(f"{event_id}: 盲评 DC={dc:.6f} < {BLIND_DC_GATE}")
    if check_params and params_sha256() != golden.get("params_sha256"):
        failures.append("参数文件 SHA-256 与黄金基线不一致")
    return rows, failures


def main() -> int:
    """写出 golden.json 并打印各场次 DC。"""
    cfg = load_basin_config()
    prm = load_params(PARAMS_PATH)
    payload = {
        "params_sha256": params_sha256(),
        "events": compute_current_metrics(prm, cfg),
    }
    GOLDEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"已写入 {GOLDEN_PATH.relative_to(ROOT)}")
    for event_id, metrics in payload["events"].items():
        print(f"  {event_id}: DC={metrics['dc']:.6f}  RMSE={metrics['rmse']:.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
