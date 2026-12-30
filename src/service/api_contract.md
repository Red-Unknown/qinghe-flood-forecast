# 服务层共享契约（集成方冻结，W-05 实现，W-06 消费）

## 冻结接口（W-06 严格按此调用；W-05 严格按此实现）

### `src.service.forecast`
```python
def create_forecast(event_id: str, scheme_id: str | None = None,
                    operator: str = "system", forecast_id: str | None = None) -> dict
# forecast_id 为可选扩展：异步接口预置编号后传入，保证任务令牌与结果编号一致；
# 未传时按 "{event_id}-{uuid12}" 生成。既有三参数调用保持兼容。
# 返回 {"forecast_id": str, "status": "success"|"failed", "dc": float|None,
#        "rmse": float|None, "peak_error": float|None, "time_error": float|None,
#        "hydrograph": list[dict], "warnings": list[dict], "snapshot_id": str|None,
#        "scheme": dict, "error": str|None}

def get_forecast(forecast_id: str) -> dict | None
# 从 repo 读回，结构同上，hydrograph 从快照 result.json 恢复

def list_forecasts(event_id: str | None = None, status: str | None = None,
                   limit: int = 50, offset: int = 0) -> tuple[list[dict], int]
```

### `src.service.scheme`
```python
def list_schemes() -> list[dict]
def add_scheme(scheme_id: str, model_version: str, param_version: str,
               basin_config: str, activate: bool = False) -> dict
def activate_scheme(scheme_id: str) -> dict
def get_active_scheme() -> dict | None
```

### `src.service.ingest_service`
```python
def ingest_event(event_id: str, csv_path: str, strict: bool = True) -> dict
# strict=True（默认）：除短时缺测插补外任何质控问题 -> ValueError，原始报文仍先归档
# 同一 event_id 重复摄取整体替换 events 行（raw_events 保持 append-only）
# 返回 {"event_id", "rows", "quality_flag": {0:int,1:int}, "issues": list[dict], "raw_id": int}
```

### `src.service.issuer`
```python
ALLOWED_ISSUE_ROLES = {"validator", "admin"}
def issue_forecast(forecast_id: str, role: str, operator: str, note: str = "") -> dict
# 角色非法 -> PermissionError；预测不存在 -> KeyError；未 success -> ValueError
# 返回 {"issue_id": int, "published": True, "snapshot_id": str, "signature": str}

def replay_forecast(forecast_id: str) -> dict
# 返回 {"replay_id", "identical": bool, "max_abs_diff": float}
```

### `src.service.scheduler`
```python
def start_scheduler() -> None   # APScheduler BackgroundScheduler, interval 300s 巡检未完成的 queued 预报
def stop_scheduler() -> None
```

## 快照布局（W-05 实现）
`data/snapshots/<forecast_id>/{input.csv, initial_state.json, manifest.json, result.json, signature.txt}`

## 错误语义
- `PermissionError` → API 映射 403
- `KeyError` / `FileNotFoundError` → API 映射 404
- `ValueError` → API 映射 400
- 其他 → 500
