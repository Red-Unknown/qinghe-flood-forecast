"""API 契约：健康检查、列表形状、404/403/422 错误映射与 OpenAPI 路径。"""
from __future__ import annotations

EXPECTED_PATHS = {
    "/health",
    "/api/v1/ingest",
    "/api/v1/forecasts",
    "/api/v1/forecasts/{forecast_id}",
    "/api/v1/forecasts/{forecast_id}/issue",
    "/api/v1/forecasts/{forecast_id}/replay",
    "/api/v1/forecasts/{forecast_id}/audit",
    "/api/v1/forecasts/{forecast_id}/result.json",
    "/api/v1/forecasts/{forecast_id}/hydrograph.png",
    "/api/v1/forecasts/{forecast_id}/hydrograph.svg",
    "/api/v1/schemes",
    "/api/v1/schemes/{scheme_id}/activate",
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


def test_openapi_contains_contract_paths(api_client):
    """GET /openapi.json 暴露全部冻结的服务契约路径。"""
    response = api_client.get("/openapi.json")
    assert response.status_code == 200
    paths = set(response.json()["paths"])
    assert EXPECTED_PATHS <= paths
