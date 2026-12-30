"""端到端：预报输入来源切换（原始 CSV → 质控入库），两条路径结果必须一致。"""
from __future__ import annotations

import json
from pathlib import Path

CSV_PATH = Path(__file__).resolve().parents[1] / "data" / "event1_正常.csv"


def _manifest(isolated_repo, forecast_id: str) -> dict:
    """读取快照 manifest。"""
    snapshot = isolated_repo.get_snapshot(forecast_id)
    assert snapshot is not None
    path = Path(snapshot["dir_path"]) / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_forecast_prefers_ingested_rows(api_client, isolated_repo):
    """（输入数据：同一场次先后在"未入库"与"已入库"两种状态下各预报一次；
    预期结果：来源标记分别为原始 CSV 与 events 表，DC 完全一致）"""
    before = api_client.post(
        "/api/v1/forecasts",
        json={"event_id": "event1", "mode": "sync", "operator": "tester"},
    )
    assert before.status_code == 201, before.text
    first = before.json()
    assert _manifest(isolated_repo, first["forecast_id"])["input_source"].startswith("原始 CSV")

    ingest = api_client.post(
        "/api/v1/ingest",
        json={"event_id": "event1", "csv_path": str(CSV_PATH)},
    )
    assert ingest.status_code == 201, ingest.text

    after = api_client.post(
        "/api/v1/forecasts",
        json={"event_id": "event1", "mode": "sync", "operator": "tester"},
    )
    assert after.status_code == 201, after.text
    second = after.json()
    assert _manifest(isolated_repo, second["forecast_id"])["input_source"].startswith("events 表")

    assert second["status"] == "success"
    assert abs(second["dc"] - first["dc"]) < 1e-12
    assert len(second["hydrograph"]) == 40
