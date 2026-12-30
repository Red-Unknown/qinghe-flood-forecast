"""API 契约：健康检查、摄取质控、列表形状、404/403/422 错误映射与 OpenAPI 路径。"""
from __future__ import annotations

from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "data"

EXPECTED_PATHS = {
    "/health",
    "/api/v1/ingest",
    "/api/v1/forecasts",
    "/api/v1/forecasts/compare",
    "/api/v1/forecasts/compare.png",
    "/api/v1/forecasts/{forecast_id}",
    "/api/v1/forecasts/{forecast_id}/issue",
    "/api/v1/forecasts/{forecast_id}/replay",
    "/api/v1/forecasts/{forecast_id}/audit",
    "/api/v1/forecasts/{forecast_id}/result.json",
    "/api/v1/forecasts/{forecast_id}/hydrograph.png",
    "/api/v1/forecasts/{forecast_id}/hydrograph.svg",
    "/api/v1/schemes",
    "/api/v1/schemes/{scheme_id}",
    "/api/v1/schemes/{scheme_id}/activate",
    "/api/v1/corrections/run",
    "/api/v1/alerts",
    "/api/v1/alerts/{forecast_id}/notify",
    "/api/v1/ensembles",
    "/api/v1/ensembles/{ensemble_id}",
    "/api/v1/ensembles/{ensemble_id}/fan.png",
    "/api/v1/qc/patrol",
    "/api/v1/qc/patrols",
    "/api/v1/scheduler/trigger",
}


def test_health_returns_ok(api_client):
    """GET /health 返回 200 且状态、版本与数据库检查字段齐全。"""
    response = api_client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"] == "1.0.0"
    assert payload["db"] == "ok"
    assert payload["ts"]


def test_forecast_list_shape(api_client):
    """GET /api/v1/forecasts 返回 items/total/limit/offset 四字段且默认分页为 50/0。"""
    response = api_client.get("/api/v1/forecasts")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"items", "total", "limit", "offset"}
    assert payload["items"] == []
    assert payload["total"] == 0
    assert payload["limit"] == 50
    assert payload["offset"] == 0


def test_unknown_forecast_returns_404(api_client):
    """GET /api/v1/forecasts/{不存在编号} 按契约映射为 404。"""
    response = api_client.get("/api/v1/forecasts/not-exist")
    assert response.status_code == 404
    assert "not-exist" in response.json()["detail"]


def test_guest_role_issue_returns_403(api_client):
    """POST 签发接口使用 guest 角色时返回 403。"""
    response = api_client.post(
        "/api/v1/forecasts/not-exist/issue",
        json={"role": "guest", "operator": "tester"},
    )
    assert response.status_code == 403
    assert "guest" in response.json()["detail"]


def test_malformed_forecast_body_returns_422(api_client):
    """POST /api/v1/forecasts 缺少必填 event_id 时由 Pydantic 返回 422。"""
    response = api_client.post("/api/v1/forecasts", json={"mode": "sync"})
    assert response.status_code == 422
    assert any(error["loc"][-1] == "event_id" for error in response.json()["detail"])


def test_ingest_dirty_csv_returns_400(api_client, isolated_repo):
    """（输入数据：含负雨量的 event1_负值.csv，默认严格模式；
    预期结果：HTTP 400、错误信息含行号定位、events 表不写入任何行）"""
    response = api_client.post(
        "/api/v1/ingest",
        json={"event_id": "event1", "csv_path": str(DATA_DIR / "event1_负值.csv")},
    )
    assert response.status_code == 400
    assert "数据校验未通过" in response.json()["detail"]
    assert isolated_repo.get_event_rows("event1") == []


def test_ingest_non_strict_keeps_good_rows(api_client):
    """（输入数据：同一份负值 CSV，显式 strict=false；
    预期结果：HTTP 201、问题行被剔除后入库 39 行）"""
    response = api_client.post(
        "/api/v1/ingest",
        json={
            "event_id": "event1",
            "csv_path": str(DATA_DIR / "event1_负值.csv"),
            "strict": False,
        },
    )
    assert response.status_code == 201
    assert response.json()["rows"] == 39
    assert response.json()["issues"]


def test_ingest_normal_csv_returns_201(api_client):
    """（输入数据：event1_正常.csv，默认严格模式；
    预期结果：HTTP 201、40 行、质量标记全为实测、无问题清单）"""
    response = api_client.post(
        "/api/v1/ingest",
        json={"event_id": "event1", "csv_path": str(DATA_DIR / "event1_正常.csv")},
    )
    assert response.status_code == 201
    payload = response.json()
    assert payload["rows"] == 40
    assert payload["quality_flag"] == {"0": 40, "1": 0}
    assert payload["issues"] == []


def test_openapi_contains_contract_paths(api_client):
    """GET /openapi.json 暴露全部冻结的服务契约路径。"""
    response = api_client.get("/openapi.json")
    assert response.status_code == 200
    paths = set(response.json()["paths"])
    assert EXPECTED_PATHS <= paths


def test_web_workbench_index_returns_html(api_client):
    """GET / 返回 O4 Web 工作台 HTML 页面。"""
    response = api_client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "青河流域洪水预报值班工作台" in response.text


def test_ingest_inline_dirty_csv_returns_400(api_client, isolated_repo):
    """在线提交含负值的 CSV 文本应返回 400 且不写 events 表。"""
    dirty_csv = "\n".join([
        "时间,P_青岭(mm),P_石林(mm),P_溪口(mm),P_龙潭(mm),P_白沙(mm),P_梅溪(mm),面雨量P(mm),蒸发皿EM(mm),实测流量Q(m3/s)",
        "2023-07-01 00:00:00,0,0,0,0,0,0,0,1.0,10.0",
        "2023-07-01 06:00:00,-5,0,0,0,0,0,-1.1,1.0,10.5",
    ])
    response = api_client.post(
        "/api/v1/ingest",
        json={"event_id": "demo-inline", "csv_content": dirty_csv, "strict": True},
    )
    assert response.status_code == 400
    assert isolated_repo.get_event_rows("demo-inline") == []


def test_unknown_ensemble_and_alert_notify_return_404(api_client):
    """不存在的集合预报和预警补发均按契约返回 404。"""
    assert api_client.get("/api/v1/ensembles/no-such-ens").status_code == 404
    assert api_client.get("/api/v1/ensembles/no-such-ens/fan.png").status_code == 404
    assert api_client.post("/api/v1/alerts/no-such-fc/notify", json={}).status_code == 404
