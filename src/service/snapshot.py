"""预报快照：固化输入、初始状态、参数/配置指纹、结果与 HMAC 签名。"""
from __future__ import annotations

import platform
from typing import Any

import pandas as pd

from ..core.config import load_mechanics_config
from . import replay_core
from .replay_core import LazyRepository

repo = LazyRepository()


def create_snapshot(
    forecast_id: str,
    event_id: str,
    scheme: dict[str, Any],
    prm: dict[str, float],
    params_path: str,
    input_df: pd.DataFrame,
    state0: dict[str, float],
    result: Any,
    metrics: dict[str, float],
    warnings: list[dict[str, Any]],
    operator: str,
    input_source: str = "未记录",
) -> str:
    """写出五件套快照并登记到仓储，返回 ``snap-<forecast_id>``。

    ``prm`` 保留在冻结签名中；实际参数指纹取参数文件字节，保证可复现。
    ``input_source`` 记录本次输入取自质控库还是现场质控的原始 CSV。
    """
    del prm, event_id

    cfg = load_mechanics_config()
    runtime = cfg["runtime"]
    dir_path = replay_core.resolve_path(runtime["snapshot_root"]) / forecast_id
    dir_path.mkdir(parents=True, exist_ok=True)

    input_path = dir_path / "input.csv"
    input_df.to_csv(input_path, index=False, encoding="utf-8-sig")
    input_sha256 = replay_core.sha256_file(input_path)

    param_sha256 = replay_core.sha256_file(params_path)
    basin_config = scheme.get("basin_config") or "configs/basin.yaml"
    basin_sha256 = replay_core.sha256_file(basin_config)

    state_json = replay_core.canonical_json(state0)
    (dir_path / "initial_state.json").write_text(state_json, encoding="utf-8")

    manifest = {
        "forecast_id": forecast_id,
        "scheme_id": scheme["scheme_id"],
        "model_version": scheme["model_version"],
        "param_version": scheme["param_version"],
        "input_source": input_source,
        "param_sha256": param_sha256,
        "basin_config_sha256": basin_sha256,
        "input_sha256": input_sha256,
        "operator": operator,
        "ts_utc8": replay_core.utc8_now(),
        "python_version": platform.python_version(),
        "requirements_sha256": replay_core.sha256_file("requirements.txt"),
    }
    manifest_json = replay_core.canonical_json(manifest)
    (dir_path / "manifest.json").write_text(manifest_json, encoding="utf-8")

    result_json = replay_core.canonical_json(
        {
            "hydrograph": replay_core.build_hydrograph(input_df, result.Q),
            "metrics": metrics,
            "warnings": warnings,
        }
    )
    (dir_path / "result.json").write_text(result_json, encoding="utf-8")

    signature = replay_core.compute_signature(manifest_json, input_sha256, result_json, cfg)
    (dir_path / "signature.txt").write_text(signature, encoding="utf-8")

    snapshot_id = f"snap-{forecast_id}"
    repo.save_snapshot(
        snapshot_id=snapshot_id,
        forecast_id=forecast_id,
        dir_path=str(dir_path),
        input_sha256=input_sha256,
        param_sha256=param_sha256,
        model_version=scheme["model_version"],
        initial_state_json=state_json,
        operator=operator,
        ts_utc8=manifest["ts_utc8"],
        signature=signature,
    )
    return snapshot_id
