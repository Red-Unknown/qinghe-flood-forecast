"""端到端测试：覆盖 O1 实时校正、O2 预警推送回执、O3 集合预报与 O4 页面。"""
from __future__ import annotations

from unittest.mock import MagicMock


def test_optional_features_end_to_end(api_client, monkeypatch):
    # 1. 创建大洪水预报（event2）以触发 O2 超警与推送回执
    resp_fc = api_client.post(
        "/api/v1/forecasts",
        json={"event_id": "event2", "mode": "sync", "operator": "e2e"},
    )
    assert resp_fc.status_code == 201
    fc = resp_fc.json()
    forecast_id = fc["forecast_id"]

    # 2. O2：查询预警与默认回执（inbox_log=sent, webhook=skipped）
    resp_alerts = api_client.get("/api/v1/alerts", params={"forecast_id": forecast_id})
    assert resp_alerts.status_code == 200
    alert_data = resp_alerts.json()
    assert alert_data["total_alerts"] == 1
    assert alert_data["total_notifications"] >= 2

    # 3. O2：模拟 Webhook 200 手动补发
    fake_resp = MagicMock(status_code=200, text="ok")
    monkeypatch.setattr("src.service.alerts.httpx.post", lambda *a, **kw: fake_resp)
    resp_notify = api_client.post(
        f"/api/v1/alerts/{forecast_id}/notify",
        json={"webhook_url": "https://example.invalid/hook"},
    )
    assert resp_notify.status_code == 200
    webhook_receipts = [
        r for r in resp_notify.json()["receipts"] if r["channel"] == "webhook"
    ]
    assert webhook_receipts and webhook_receipts[0]["status"] == "sent"

    # 4. O1：运行带初始蓄水偏差的实时滚动校正
    resp_corr = api_client.post(
        "/api/v1/corrections/run",
        json={"event_id": "event2", "gain": 0.35, "state_bias_scale": 0.5},
    )
    assert resp_corr.status_code == 200
    corr = resp_corr.json()
    assert len(corr["series"]) == 40
    assert corr["metrics_corrected"]["rmse"] < corr["metrics_open"]["rmse"]

    # 5. O3：并行运行 15 情景集合预报并拉取扇形图
    resp_ens = api_client.post(
        "/api/v1/ensembles",
        json={"max_workers": 4, "operator": "e2e"},
    )
    assert resp_ens.status_code == 201
    ens = resp_ens.json()
    ens_id = ens["ensemble_id"]
    assert ens["member_count"] == 15
    assert api_client.get("/api/v1/ensembles").json()["items"][0]["ensemble_id"] == ens_id
    assert api_client.get(f"/api/v1/ensembles/{ens_id}").status_code == 200
    resp_fan = api_client.get(f"/api/v1/ensembles/{ens_id}/fan.png")
    assert resp_fan.status_code == 200
    assert resp_fan.content.startswith(b"\x89PNG")

    # 6. O4：工作台页面与静态资源可访问
    assert api_client.get("/").status_code == 200
    assert api_client.get("/static/app.js").status_code == 200
    assert api_client.get("/static/styles.css").status_code == 200
