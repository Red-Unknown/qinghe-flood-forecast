"""青河流域洪水预报系统 FastAPI 应用。

路由严格按 ``src/service/api_contract.md`` 的冻结服务契约编排；本模块只负责
HTTP 传输层，不做业务计算。
"""

from __future__ import annotations

import io
import json
import logging
import math
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any

import matplotlib
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from src.api.deps import get_repo
from src.api.schemas import (
    ForecastCreateRequest,
    IngestRequest,
    IssueRequest,
    SchemeCreateRequest,
)
from src.repository.db import PROJECT_ROOT, open_repository
from src.repository.repo import Repository
from src.service.forecast import create_forecast, get_forecast, list_forecasts
from src.service.ingest_service import ingest_event
from src.service.issuer import ALLOWED_ISSUE_ROLES, issue_forecast, replay_forecast
from src.service.scheme import activate_scheme, add_scheme, list_schemes

try:
    from src.service.scheduler import start_scheduler, stop_scheduler
except ImportError:  # W-05 可能尚未交付调度器，API 本身仍须可启动
    def start_scheduler() -> None:
        return None

    def stop_scheduler() -> None:
        return None

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

_CJK_FONTS = ("Microsoft YaHei", "SimHei", "Noto Sans SC", "Noto Sans CJK SC")
_installed_fonts = {font.name for font in font_manager.fontManager.ttflist}
for _font in _CJK_FONTS:
    if _font in _installed_fonts:
        matplotlib.rcParams["font.sans-serif"] = [_font, "DejaVu Sans"]
        matplotlib.rcParams["axes.unicode_minus"] = False
        break

logger = logging.getLogger(__name__)

RepoDependency = Annotated[Repository, Depends(get_repo)]

app = FastAPI(title="青河流域洪水预报系统 API", version="1.0.0")
# 开发期允许所有来源；部署到生产环境前应收敛白名单。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _error_detail(exc: Exception) -> str:
    if isinstance(exc, OSError):
        return str(exc)
    return str(exc.args[0]) if exc.args else str(exc)


@app.exception_handler(PermissionError)
def _permission_error(_: Request, exc: PermissionError) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": _error_detail(exc) or "权限不足"})


@app.exception_handler(KeyError)
def _key_error(_: Request, exc: KeyError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": _error_detail(exc)})


@app.exception_handler(FileNotFoundError)
def _file_not_found_error(_: Request, exc: FileNotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": _error_detail(exc)})


@app.exception_handler(ValueError)
def _value_error(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": _error_detail(exc)})


@app.on_event("startup")
def _on_startup() -> None:
    try:
        start_scheduler()
    except Exception as exc:  # 调度器不可用时不应阻断 API 启动
        logger.warning("调度器启动失败，API 继续运行: %s", exc)


@app.on_event("shutdown")
def _on_shutdown() -> None:
    try:
        stop_scheduler()
    except Exception as exc:  # 关停失败不影响进程退出
        logger.warning("调度器停止失败: %s", exc)


@app.get("/health", tags=["health"], summary="健康检查")
def health() -> dict[str, Any]:
    """检查 API 进程与 SQLite 仓储是否可用。"""
    db = "ok"
    try:
        repo = open_repository()
        try:
            repo._conn.execute("SELECT 1").fetchone()
        finally:
            repo.close()
    except Exception:
        db = "error"
    return {
        "status": "ok",
        "version": "1.0.0",
        "db": db,
        "ts": datetime.now(timezone(timedelta(hours=8))).isoformat(),
    }


@app.post(
    "/api/v1/ingest",
    status_code=201,
    responses={
        400: {"description": "数据校验失败（ValueError），原始报文已留档"},
        404: {"description": "CSV 文件不存在（FileNotFoundError）"},
    },
    tags=["ingestion"],
    summary="摄取场次 CSV 并入库",
)
def ingest(payload: IngestRequest) -> dict[str, Any]:
    return ingest_event(payload.event_id, payload.csv_path, payload.strict)


@app.post(
    "/api/v1/forecasts",
    status_code=201,
    responses={202: {"description": "预报已提交后台任务"}},
    tags=["forecasts"],
    summary="创建预报（同步或异步）",
)
def create(
    payload: ForecastCreateRequest, background_tasks: BackgroundTasks
) -> JSONResponse:
    if payload.mode == "async":
        forecast_id = f"{payload.event_id}-{uuid.uuid4().hex[:12]}"
        background_tasks.add_task(
            create_forecast,
            payload.event_id,
            payload.scheme_id,
            payload.operator,
            forecast_id,
        )
        return JSONResponse(
            status_code=202, content={"forecast_id": forecast_id, "status": "queued"}
        )
    result = create_forecast(payload.event_id, payload.scheme_id, payload.operator)
    return JSONResponse(status_code=201, content=result)


@app.get(
    "/api/v1/forecasts/{forecast_id}",
    responses={404: {"description": "预报不存在"}},
    tags=["forecasts"],
    summary="按编号读取预报",
)
def read_forecast(forecast_id: str) -> dict[str, Any]:
    result = get_forecast(forecast_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"预报不存在: {forecast_id}")
    return result


@app.get("/api/v1/forecasts", tags=["forecasts"], summary="分页查询预报列表")
def list_forecast_items(
    event_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    items, total = list_forecasts(
        event_id=event_id, status=status, limit=limit, offset=offset
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def _load_result(forecast_id: str, repo: Repository) -> dict[str, Any]:
    """读取快照 result.json；预报或结果文件不存在时映射为 404。"""
    if get_forecast(forecast_id) is None:
        raise HTTPException(status_code=404, detail=f"预报不存在: {forecast_id}")
    snapshot = repo.get_snapshot(forecast_id)
    candidates: list[Path] = []
    if snapshot and snapshot.get("dir_path"):
        candidates.append(Path(snapshot["dir_path"]))
    candidates.append(PROJECT_ROOT / "data" / "snapshots" / forecast_id)
    for base in candidates:
        result_path = base if base.is_absolute() else PROJECT_ROOT / base
        result_path = result_path / "result.json"
        if result_path.is_file():
            return json.loads(result_path.read_text(encoding="utf-8"))
    raise HTTPException(status_code=404, detail=f"预报结果不存在: {forecast_id}")


_X_KEYS = ("step", "t", "time", "timestamp", "index", "i")
_OBS_KEYS = ("q_obs", "obs", "observed", "q", "qo")
_SIM_KEYS = ("q_sim", "sim", "simulated", "q_pred", "pred", "qhat")
_RAIN_KEYS = ("areal_p", "p", "rain", "precip", "rainfall")


def _pick(point: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if point.get(key) is not None:
            return point[key]
    return None


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def _render_hydrograph(
    forecast_id: str, points: list[Any], fmt: str, overlay: bool
) -> bytes:
    xs: list[float] = []
    obs: list[float] = []
    sim: list[float] = []
    rain: list[float] = []
    for index, point in enumerate(points):
        if not isinstance(point, dict):
            continue
        x_value = _pick(point, _X_KEYS)
        xs.append(_number(x_value) if isinstance(x_value, (int, float, str)) else index)
        obs.append(_number(_pick(point, _OBS_KEYS)))
        sim.append(_number(_pick(point, _SIM_KEYS)))
        rain.append(_number(_pick(point, _RAIN_KEYS)))

    fig, ax = plt.subplots(figsize=(9, 4.5), dpi=120)
    ax.plot(xs, obs, color="#1f77b4", lw=1.8, label="实测流量")
    ax.plot(xs, sim, color="#d62728", lw=1.6, ls="--", label="预报流量")
    ax.set_title(f"预报 {forecast_id} 洪水过程线")
    ax.set_xlabel("时段序号")
    ax.set_ylabel("流量 (m³/s)")
    ax.grid(alpha=0.2)

    handles, labels = ax.get_legend_handles_labels()
    if overlay and any(not math.isnan(value) for value in rain):
        ax_right = ax.twinx()
        ax_right.bar(xs, rain, width=0.6, color="#6baed6", alpha=0.35, label="面雨量")
        ax_right.set_ylabel("面雨量 (mm)")
        handles_right, labels_right = ax_right.get_legend_handles_labels()
        handles += handles_right
        labels += labels_right
    ax.legend(handles, labels, loc="upper right", fontsize=8)

    fig.tight_layout()
    buffer = io.BytesIO()
    fig.savefig(buffer, format=fmt, bbox_inches="tight")
    plt.close(fig)
    return buffer.getvalue()


@app.get(
    "/api/v1/forecasts/{forecast_id}/hydrograph.png",
    responses={404: {"description": "预报或结果文件不存在"}},
    tags=["forecasts"],
    summary="渲染洪水过程线 PNG",
)
def hydrograph_png(
    forecast_id: str,
    repo: RepoDependency,
    overlay: bool = Query(default=True, description="是否叠加面雨量"),
) -> Response:
    result = _load_result(forecast_id, repo)
    content = _render_hydrograph(
        forecast_id, result.get("hydrograph", []), "png", overlay
    )
    return Response(content=content, media_type="image/png")


@app.get(
    "/api/v1/forecasts/{forecast_id}/hydrograph.svg",
    responses={404: {"description": "预报或结果文件不存在"}},
    tags=["forecasts"],
    summary="渲染洪水过程线 SVG",
)
def hydrograph_svg(
    forecast_id: str,
    repo: RepoDependency,
    overlay: bool = Query(default=True, description="是否叠加面雨量"),
) -> Response:
    result = _load_result(forecast_id, repo)
    content = _render_hydrograph(
        forecast_id, result.get("hydrograph", []), "svg", overlay
    )
    return Response(content=content, media_type="image/svg+xml")


@app.get(
    "/api/v1/forecasts/{forecast_id}/result.json",
    responses={404: {"description": "预报或结果文件不存在"}},
    tags=["forecasts"],
    summary="读取完整预报结果",
)
def read_result(forecast_id: str, repo: RepoDependency) -> JSONResponse:
    return JSONResponse(content=_load_result(forecast_id, repo))


@app.get("/api/v1/schemes", tags=["schemes"], summary="列出全部预报方案")
def read_schemes() -> dict[str, Any]:
    return {"items": list_schemes()}


@app.post(
    "/api/v1/schemes",
    status_code=201,
    tags=["schemes"],
    summary="新增或更新预报方案",
)
def create_scheme(payload: SchemeCreateRequest) -> dict[str, Any]:
    return add_scheme(
        payload.scheme_id,
        payload.model_version,
        payload.param_version,
        payload.basin_config,
        payload.activate,
    )


@app.post(
    "/api/v1/schemes/{scheme_id}/activate",
    tags=["schemes"],
    summary="激活指定预报方案",
)
def activate(scheme_id: str) -> dict[str, Any]:
    return activate_scheme(scheme_id)


@app.post(
    "/api/v1/forecasts/{forecast_id}/issue",
    responses={
        400: {"description": "预报状态不满足签发条件（ValueError）"},
        403: {"description": "角色无权签发（PermissionError）"},
        404: {"description": "预报不存在（KeyError）"},
    },
    tags=["forecasts"],
    summary="签发预报并生成快照签名",
)
def issue(forecast_id: str, payload: IssueRequest) -> dict[str, Any]:
    if payload.role not in ALLOWED_ISSUE_ROLES:
        raise HTTPException(status_code=403, detail=f"角色 {payload.role!r} 无权签发预报")
    return issue_forecast(forecast_id, payload.role, payload.operator, payload.note)


@app.post(
    "/api/v1/forecasts/{forecast_id}/replay",
    tags=["forecasts"],
    summary="重放预报并校验结果一致性",
)
def replay(forecast_id: str) -> dict[str, Any]:
    return replay_forecast(forecast_id)


@app.get(
    "/api/v1/forecasts/{forecast_id}/audit",
    tags=["audit"],
    summary="读取预报审计日志",
)
def audit(forecast_id: str, repo: RepoDependency) -> dict[str, Any]:
    return {"items": repo.list_audit(forecast_id)}
