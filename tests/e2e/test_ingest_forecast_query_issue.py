"""端到端：摄取 -> 同步预报 -> 查询 -> 签发 -> 重放 -> 审计（全程临时库）。"""
from __future__ import annotations

from pathlib import Path

CSV_PATH = Path(__file__).resolve().parents[1] / "data" / "event1_正常.csv"


def test_ingest_forecast_query_issue_replay_audit(api_client):
    """（输入数据：event1 正常 CSV 与默认激活方案；
    预期结果：全链路 HTTP 200/201、DC>=0.99、重放 identical=True、审计 >=2 条）"""
    ingest = api_client.post(
        "/api/v1/ingest",
        json={"event_id": "event1", "csv_path": str(CSV_PATH)},
    )
    assert ingest.status_code == 201, ingest.text
    assert ingest.json()["rows"] == 40

    created = api_client.post(
        "/api/v1/forecasts",
        json={"event_id": "event1", "mode": "sync", "operator": "tester"},
    )
    assert created.status_code == 201, created.text
    result = created.json()
    assert result["status"] == "success", result.get("error")
    assert result["dc"] >= 0.99
    forecast_id = result["forecast_id"]

    queried = api_client.get(f"/api/v1/forecasts/{forecast_id}")
    assert queried.status_code == 200
    assert queried.json()["forecast_id"] == forecast_id
    assert queried.json()["status"] == "success"

    issued = api_client.post(
        f"/api/v1/forecasts/{forecast_id}/issue",
        json={"role": "validator", "operator": "tester", "note": "e2e"},
    )
    assert issued.status_code == 200, issued.text
    assert issued.json()["published"] is True

    replayed = api_client.post(f"/api/v1/forecasts/{forecast_id}/replay")
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["identical"] is True

    audit = api_client.get(f"/api/v1/forecasts/{forecast_id}/audit")
    assert audit.status_code == 200
    actions = [row["action"] for row in audit.json()["items"]]
    assert "issue" in actions and "replay" in actions
    assert len(audit.json()["items"]) >= 2
