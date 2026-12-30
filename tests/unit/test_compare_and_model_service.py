"""M3 跨方案过程线对比与独立模型计算服务单元测试。"""
from __future__ import annotations

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.core.config import event_path, load_basin_config, load_params
from src.core.simulate import simulate
from src.model_service.app import app as model_app
from src.service import forecast as forecast_svc
from src.service.replay_core import load_state0


def test_forecast_compare_api_and_png(api_client):
    # 准备两套方案针对同一场次 event2 的预报
    api_client.post(
        "/api/v1/schemes",
        json={
            "scheme_id": "cmp-main",
            "model_version": "xaj-v2-linear-reservoir",
            "param_version": "params/qinghe/calib-v1.yaml",
            "basin_config": "configs/basin.yaml",
            "activate": True,
        },
    )
    api_client.post(
        "/api/v1/schemes",
        json={
            "scheme_id": "cmp-alt",
            "model_version": "xaj-v2-linear-reservoir",
            "param_version": "params/qinghe/calib-v1-alt.yaml",
            "basin_config": "configs/basin.yaml",
            "activate": False,
        },
    )
    f1 = api_client.post(
        "/api/v1/forecasts", json={"event_id": "event2", "scheme_id": "cmp-main"}
    ).json()
    f2 = api_client.post(
        "/api/v1/forecasts", json={"event_id": "event2", "scheme_id": "cmp-alt"}
    ).json()
    f3 = api_client.post(
        "/api/v1/forecasts", json={"event_id": "event1", "scheme_id": "cmp-main"}
    ).json()

    # 正常同场次对比
    ids = f"{f1['forecast_id']},{f2['forecast_id']}"
    r_json = api_client.get("/api/v1/forecasts/compare", params={"forecast_ids": ids})
    assert r_json.status_code == 200
    body = r_json.json()
    assert body["event_id"] == "event2"
    assert len(body["items"]) == 2
    assert len(body["aligned"]) == 40

    r_png = api_client.get("/api/v1/forecasts/compare.png", params={"forecast_ids": ids})
    assert r_png.status_code == 200
    assert r_png.content.startswith(b"\x89PNG")

    # 边界错误：少于 2 个 -> 400；跨场次 -> 400；不存在 -> 404
    r_one = api_client.get(
        "/api/v1/forecasts/compare", params={"forecast_ids": f1["forecast_id"]}
    )
    assert r_one.status_code == 400
    assert api_client.get(
        "/api/v1/forecasts/compare",
        params={"forecast_ids": f"{f1['forecast_id']},{f3['forecast_id']}"},
    ).status_code == 400
    assert api_client.get(
        "/api/v1/forecasts/compare",
        params={"forecast_ids": f"{f1['forecast_id']},no-such-fc"},
    ).status_code == 404


def test_standalone_model_service_matches_local_simulate():
    cfg = load_basin_config()
    df = pd.read_csv(event_path("event2", cfg), encoding=cfg["data_source"]["encoding"])
    p = df["面雨量P(mm)"].to_numpy(float)
    em = df["蒸发皿EM(mm)"].to_numpy(float)
    st0 = load_state0("event2", cfg)
    prm_path = "params/qinghe/calib-v1.yaml"
    local_res = simulate(
        p, em, load_params(prm_path), st0,
        u_conv=float(cfg["basin"]["u_conv"]), dt_h=float(cfg["basin"]["dt_h"]),
    )

    client = TestClient(model_app)
    r_h = client.get("/health")
    assert r_h.status_code == 200
    assert r_h.json()["status"] == "ok"

    r_sim = client.post(
        "/simulate",
        json={
            "P": p.tolist(),
            "EM": em.tolist(),
            "state0": st0,
            "param_version": prm_path,
            "u_conv": float(cfg["basin"]["u_conv"]),
            "dt_h": float(cfg["basin"]["dt_h"]),
        },
    )
    assert r_sim.status_code == 200
    remote_q = np.asarray(r_sim.json()["Q"], dtype=float)
    assert np.max(np.abs(remote_q - np.asarray(local_res.Q, dtype=float))) == 0.0


def test_forecast_uses_remote_model_service_and_tracks_failure(isolated_repo, monkeypatch):
    del isolated_repo
    model_client = TestClient(model_app)

    def _fake_post(url: str, json: dict, timeout: float):
        assert url == "http://model.test/simulate"
        assert timeout > 0
        return model_client.post("/simulate", json=json)

    monkeypatch.setenv("QINGHE_MODEL_SERVICE_URL", "http://model.test")
    monkeypatch.setattr("src.service.forecast.httpx.post", _fake_post)
    ok_res = forecast_svc.create_forecast("event2", operator="remote-test")
    assert ok_res["status"] == "success"
    assert ok_res["dc"] == pytest.approx(0.998388, abs=1e-5)

    # 模拟模型服务不可达 -> 任务落库 failed 且错误信息可追踪
    def _down(*_args, **_kwargs):
        raise httpx.ConnectError("model service unreachable")

    monkeypatch.setattr("src.service.forecast.httpx.post", _down)
    fail_res = forecast_svc.create_forecast("event2", operator="remote-test")
    assert fail_res["status"] == "failed"
    assert "unreachable" in (fail_res["error"] or "")
