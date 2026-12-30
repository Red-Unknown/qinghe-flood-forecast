"""预报签发与复现：角色校验、审计留痕与快照签名核验。"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..core.config import load_basin_config, load_mechanics_config, load_params
from ..core.simulate import simulate
from . import replay_core
from .replay_core import LazyRepository

repo = LazyRepository()

ALLOWED_ISSUE_ROLES = {"validator", "admin"}


def issue_forecast(
    forecast_id: str, role: str, operator: str, note: str = ""
) -> dict[str, Any]:
    """校验角色与预报状态后追加签发审计，返回签发回执。"""
    if role not in ALLOWED_ISSUE_ROLES:
        raise PermissionError(f"角色 {role} 无权签发预报")

    forecast = repo.get_forecast(forecast_id)
    if forecast is None:
        raise KeyError(f"预报不存在: {forecast_id}")
    if forecast["status"] != "success":
        raise ValueError(f"预报未成功完成，当前状态: {forecast['status']}")

    snapshot = repo.get_snapshot(forecast_id)
    if snapshot is None:
        raise KeyError(f"预报快照不存在: {forecast_id}")
    signature = replay_core.recompute_signature(
        snapshot["dir_path"], load_mechanics_config()
    )
    issue_id = repo.append_audit(
        ts=replay_core.utc8_now(),
        actor_role=role,
        operator=operator,
        action="issue",
        target_id=forecast_id,
        snapshot_id=snapshot["snapshot_id"],
        signature=signature,
        detail_json=json.dumps(
            {"note": note, "published": True}, ensure_ascii=False, sort_keys=True
        ),
    )
    return {
        "issue_id": issue_id,
        "published": True,
        "snapshot_id": snapshot["snapshot_id"],
        "signature": signature,
    }


def replay_forecast(forecast_id: str) -> dict[str, Any]:
    """从快照重放模拟，并比较过程线、文件指纹与签名。"""
    snapshot = repo.get_snapshot(forecast_id)
    if snapshot is None:
        raise KeyError(f"预报快照不存在: {forecast_id}")
    forecast = repo.get_forecast(forecast_id)
    if forecast is None:
        raise KeyError(f"预报不存在: {forecast_id}")

    directory = Path(snapshot["dir_path"])
    input_df = pd.read_csv(directory / "input.csv", encoding="utf-8-sig")
    state0 = json.loads((directory / "initial_state.json").read_text(encoding="utf-8"))
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    result_payload = replay_core.read_snapshot_result(directory)

    cfg = load_mechanics_config()
    basin_cfg = load_basin_config()
    param_path = replay_core.resolve_path(manifest["param_version"])
    param_ok = replay_core.sha256_file(param_path) == manifest.get("param_sha256")
    input_ok = replay_core.sha256_file(directory / "input.csv") == manifest.get(
        "input_sha256"
    )
    basin_config_path = "configs/basin.yaml"
    for scheme in repo.list_schemes(include_archived=True):
        if scheme["scheme_id"] == forecast["scheme_id"]:
            basin_config_path = scheme.get("basin_config") or basin_config_path
            break
    basin_ok = replay_core.sha256_file(basin_config_path) == manifest.get(
        "basin_config_sha256"
    )

    prm = load_params(param_path)
    replayed = simulate(
        input_df["面雨量P(mm)"].to_numpy(float),
        input_df["蒸发皿EM(mm)"].to_numpy(float),
        prm,
        state0,
        **replay_core.simulation_options(cfg, basin_cfg),
    )
    q_replay = np.asarray(replayed.Q, dtype=float)
    expected = np.asarray(
        [item["q_sim"] for item in result_payload.get("hydrograph", [])], dtype=float
    )
    if expected.shape == q_replay.shape and expected.size:
        max_abs_diff = float(np.max(np.abs(q_replay - expected)))
        array_equal = bool(np.array_equal(q_replay, expected))
    else:
        max_abs_diff = math.inf
        array_equal = False

    stored_signature = (directory / "signature.txt").read_text(encoding="utf-8").strip()
    signature_ok = (
        replay_core.recompute_signature(directory, cfg) == stored_signature
    )
    identical = bool(
        array_equal and param_ok and input_ok and basin_ok and signature_ok
    )

    result: dict[str, Any] = {
        "replay_id": uuid.uuid4().hex,
        "identical": identical,
        "max_abs_diff": max_abs_diff,
    }
    repo.append_audit(
        ts=replay_core.utc8_now(),
        actor_role="system",
        operator="replay",
        action="replay",
        target_id=forecast_id,
        snapshot_id=snapshot["snapshot_id"],
        signature=snapshot["signature"],
        detail_json=json.dumps(result),
    )
    return result
