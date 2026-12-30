"""M4 方案归档删除与历史预报回放兼容性测试。"""
from __future__ import annotations


def test_scheme_archive_protects_active_and_preserves_replay(api_client):
    # 1. 创建主方案并激活，用主方案跑一次 event2 预报
    assert api_client.post(
        "/api/v1/schemes",
        json={
            "scheme_id": "main-s",
            "model_version": "xaj-v2-linear-reservoir",
            "param_version": "params/qinghe/calib-v1.yaml",
            "basin_config": "configs/basin.yaml",
            "activate": True,
        },
    ).status_code == 201
    fc_main = api_client.post(
        "/api/v1/forecasts",
        json={"event_id": "event2", "scheme_id": "main-s", "operator": "tester"},
    ).json()
    fid_main = fc_main["forecast_id"]
    assert fc_main["status"] == "success"

    # 2. 创建备选方案并激活，然后尝试删除激活方案 -> 必须返回 400
    assert api_client.post(
        "/api/v1/schemes",
        json={
            "scheme_id": "alt-s",
            "model_version": "xaj-v2-linear-reservoir",
            "param_version": "params/qinghe/calib-v1-alt.yaml",
            "basin_config": "configs/basin.yaml",
            "activate": True,
        },
    ).status_code == 201
    assert api_client.delete("/api/v1/schemes/alt-s").status_code == 400

    # 3. 不存在的方案 -> 404
    assert api_client.delete("/api/v1/schemes/no-such-scheme").status_code == 404

    # 4. 切回 alt-s，归档 main-s -> 200 且默认列表隐藏、include_archived 可见
    assert api_client.post("/api/v1/schemes/alt-s/activate").status_code == 200
    res_del = api_client.delete("/api/v1/schemes/main-s")
    assert res_del.status_code == 200
    assert res_del.json()["archived"] == 1

    default_ids = [s["scheme_id"] for s in api_client.get("/api/v1/schemes").json()["items"]]
    all_resp = api_client.get("/api/v1/schemes", params={"include_archived": True})
    all_ids = [s["scheme_id"] for s in all_resp.json()["items"]]
    assert "main-s" not in default_ids
    assert "main-s" in all_ids

    # 5. 已归档方案禁止用于新预报和再次激活 -> 400
    assert api_client.post(
        "/api/v1/forecasts",
        json={"event_id": "event1", "scheme_id": "main-s"},
    ).status_code == 400
    assert api_client.post("/api/v1/schemes/main-s/activate").status_code == 400

    # 6. 历史已生成的预报在方案归档后仍可确定性重放
    replay = api_client.post(f"/api/v1/forecasts/{fid_main}/replay")
    assert replay.status_code == 200
    assert replay.json()["identical"] is True
    assert replay.json()["max_abs_diff"] == 0.0
