"""青河流域洪水预报系统 FastAPI 应用。

路由严格按 ``src/service/api_contract.md`` 的冻结服务契约编排，并扩展
O1（实时校正）、O2（预警推送与回执）、O3（集合预报）与 O4（Web 工作台）。
本模块只负责 HTTP 传输层与静态页面托管，不做核心水文计算。
"""

from __future__ import annotations

import io
import json
import logging
import math
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any

import matplotlib
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from src.api.deps import get_repo
from src.api.schemas import (
    AlertNotifyRequest,
    CorrectionRequest,
    EnsembleCreateRequest,
    ForecastCreateRequest,
    IngestRequest,
    IssueRequest,
    SchemeCreateRequest,
)
from src.repository.db import PROJECT_ROOT, open_repository
from src.repository.repo import Repository
from src.service.alerts import list_alerts_and_notifications, notify_forecast_alerts
from src.service.correction_service import run_realtime_correction
from src.service.ensemble_service import (
    get_ensemble_forecast,
    list_ensemble_forecasts,
    run_ensemble_forecast,
)
from src.service.forecast import create_forecast, get_forecast, list_forecasts
from src.service.ingest_service import ingest_event
from src.service.issuer import ALLOWED_ISSUE_ROLES, issue_forecast, replay_forecast
from src.service.scheduler import run_qc_patrol, run_scheduled_forecast
from src.service.scheme import (
    activate_scheme,
    add_scheme,
    archive_scheme,
    list_schemes,
)

try:
    from src.service.scheduler import start_scheduler, stop_scheduler
except ImportError:  # 调度器不可用时 API 本身仍须可启动
    def start_scheduler() -> None:
        return None

    def stop_scheduler() -> None:
        return None

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

_CJK_FONTS = (
    "Microsoft YaHei",
    "SimHei",
    "WenQuanYi Micro Hei",
    "WenQuanYi Zen Hei",
    "Noto Sans SC",
    "Noto Sans CJK SC",
)
_installed_fonts = {font.name for font in font_manager.fontManager.ttflist}
_HAS_CJK_FONT = False
for _font in _CJK_FONTS:
    if _font in _installed_fonts:
        matplotlib.rcParams["font.sans-serif"] = [_font, "DejaVu Sans"]
        matplotlib.rcParams["axes.unicode_minus"] = False
        _HAS_CJK_FONT = True
        break

logger = logging.getLogger(__name__)
WEB_DIR = PROJECT_ROOT / "src" / "web"

RepoDependency = Annotated[Repository, Depends(get_repo)]


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        start_scheduler()
    except Exception as exc:  # 调度器不可用时不应阻断 API 启动
        logger.warning("调度器启动失败，API 继续运行: %s", exc)
    try:
        yield
    finally:
        try:
            stop_scheduler()
        except Exception as exc:  # 关停失败不影响进程退出
            logger.warning("调度器停止失败: %s", exc)


app = FastAPI(title="青河流域洪水预报系统 API", version="1.0.0", lifespan=_lifespan)
# 开发期允许所有来源；部署到生产环境前应收敛白名单。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

if WEB_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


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


@app.get("/", include_in_schema=False)
def web_index() -> FileResponse:
    """O4 预报值班工作台首页。"""
    index_path = WEB_DIR / "index.html"
    if not index_path.is_file():
        raise HTTPException(status_code=404, detail="Web 工作台页面未找到")
    return FileResponse(index_path)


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
    return ingest_event(
        payload.event_id,
        payload.csv_path,
        payload.strict,
        csv_content=payload.csv_content,
    )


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


def _parse_compare_ids(forecast_ids: str) -> list[str]:
    ids = [item.strip() for item in forecast_ids.split(",") if item.strip()]
    # 去重但保持顺序
    unique_ids = list(dict.fromkeys(ids))
    if len(unique_ids) < 2:
        raise ValueError("跨方案对比至少需要提供 2 个不同的预报编号")
    return unique_ids


def _build_compare_payload(forecast_ids: str, repo: Repository) -> dict[str, Any]:
    ids = _parse_compare_ids(forecast_ids)
    items: list[dict[str, Any]] = []
    event_ids: set[str] = set()
    ref_times: list[str] = []
    ref_obs: list[float | None] = []
    series_map: dict[str, list[float]] = {}

    for fid in ids:
        row = repo.get_forecast(fid)
        if row is None:
            raise HTTPException(status_code=404, detail=f"预报不存在: {fid}")
        if row.get("status") != "success":
            raise ValueError(f"预报 {fid} 状态为 {row.get('status')}，无法参与对比")
        result = _load_result(fid, repo)
        hydro = result.get("hydrograph", [])
        if not hydro:
            raise ValueError(f"预报 {fid} 缺少过程线数据，无法参与对比")

        event_ids.add(str(row["event_id"]))
        if not ref_times:
            ref_times = [str(p.get("time", i)) for i, p in enumerate(hydro)]
            ref_obs = [
                None if p.get("q_obs") is None else float(p["q_obs"]) for p in hydro
            ]
        q_sim = [float(p["q_sim"]) for p in hydro]
        series_map[fid] = q_sim
        scheme = repo.get_scheme(str(row["scheme_id"])) or {}
        items.append(
            {
                "forecast_id": fid,
                "event_id": row["event_id"],
                "scheme_id": row.get("scheme_id"),
                "param_version": row.get("param_version") or scheme.get("param_version"),
                "dc": row.get("dc"),
                "rmse": row.get("rmse"),
                "peak_q": max(q_sim),
                "peak_error": row.get("peak_error"),
                "time_error": row.get("time_error"),
            }
        )

    if len(event_ids) != 1:
        raise ValueError(f"跨方案对比必须是同一场次洪水，当前包含: {sorted(event_ids)}")

    aligned = [
        {
            "step": i,
            "time": ref_times[i],
            "q_obs": ref_obs[i] if i < len(ref_obs) else None,
            "series": {fid: vals[i] for fid, vals in series_map.items() if i < len(vals)},
        }
        for i in range(len(ref_times))
    ]
    return {
        "event_id": next(iter(event_ids)),
        "items": items,
        "aligned": aligned,
    }


def _render_compare_png(payload: dict[str, Any]) -> bytes:
    aligned = payload["aligned"]
    xs = [int(p["step"]) for p in aligned]
    obs = [math.nan if p["q_obs"] is None else float(p["q_obs"]) for p in aligned]
    palette = ("#d62728", "#16a34a", "#9333ea", "#ea580c", "#0891b2")
    styles = ("--", "-.", ":", (0, (3, 1, 1, 1)))

    fig, ax = plt.subplots(figsize=(9.5, 4.8), dpi=130)
    lbl_obs = "实测流量" if _HAS_CJK_FONT else "Observed Q"
    if any(not math.isnan(v) for v in obs):
        ax.plot(xs, obs, color="#111827", lw=2.0, label=lbl_obs)
    for idx, item in enumerate(payload["items"]):
        fid = item["forecast_id"]
        ys = [float(p["series"][fid]) for p in aligned if fid in p["series"]]
        dc_txt = f"{item['dc']:.4f}" if item.get("dc") is not None else "N/A"
        label = f"{item['scheme_id']} ({fid[-6:]}, DC={dc_txt})"
        ax.plot(
            xs[: len(ys)],
            ys,
            color=palette[idx % len(palette)],
            ls=styles[idx % len(styles)],
            lw=1.7,
            label=label,
        )

    w_lbl = "警戒 500 m³/s" if _HAS_CJK_FONT else "Warning 500 m3/s"
    g_lbl = "保证 900 m³/s" if _HAS_CJK_FONT else "Guarantee 900 m3/s"
    ax.axhline(500.0, color="#d97706", ls="--", lw=1.0, alpha=0.8, label=w_lbl)
    ax.axhline(900.0, color="#dc2626", ls="--", lw=1.0, alpha=0.8, label=g_lbl)
    ax.set_title(
        f"跨方案过程线对比（{payload['event_id']}）"
        if _HAS_CJK_FONT
        else f"Multi-Scheme Hydrograph Comparison ({payload['event_id']})"
    )
    ax.set_xlabel("时段序号（Δt = 6 h）" if _HAS_CJK_FONT else "Time Step (dt = 6 h)")
    ax.set_ylabel("流量 (m³/s)" if _HAS_CJK_FONT else "Flow (m3/s)")
    ax.grid(alpha=0.2)
    ax.legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", bbox_inches="tight")
    plt.close(fig)
    return buffer.getvalue()


@app.get(
    "/api/v1/forecasts/compare",
    responses={
        400: {"description": "少于 2 个预报编号或跨场次"},
        404: {"description": "预报不存在"},
    },
    tags=["forecasts"],
    summary="跨方案过程线对比（M3）",
)
def compare_forecasts(
    repo: RepoDependency,
    forecast_ids: str = Query(..., description="逗号分隔的 2 个及以上预报编号"),
) -> dict[str, Any]:
    return _build_compare_payload(forecast_ids, repo)


@app.get(
    "/api/v1/forecasts/compare.png",
    responses={
        400: {"description": "少于 2 个预报编号或跨场次"},
        404: {"description": "预报不存在"},
    },
    tags=["forecasts"],
    summary="跨方案过程线叠图 PNG（M3）",
)
def compare_forecasts_png(
    repo: RepoDependency,
    forecast_ids: str = Query(..., description="逗号分隔的 2 个及以上预报编号"),
) -> Response:
    payload = _build_compare_payload(forecast_ids, repo)
    return Response(content=_render_compare_png(payload), media_type="image/png")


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
        xs.append(float(index) if isinstance(x_value, str) else _number(x_value))
        obs.append(_number(_pick(point, _OBS_KEYS)))
        sim.append(_number(_pick(point, _SIM_KEYS)))
        rain.append(_number(_pick(point, _RAIN_KEYS)))

    if _HAS_CJK_FONT:
        lbl_obs, lbl_sim, lbl_rain = "实测流量", "预报流量", "面雨量"
        title = f"预报 {forecast_id} 洪水过程线"
        xlabel, ylabel, rlabel = "时段序号（Δt = 6 h）", "流量 (m³/s)", "面雨量 (mm)"
    else:
        lbl_obs, lbl_sim, lbl_rain = "Observed Q", "Simulated Q", "Rainfall"
        title = f"Forecast {forecast_id} Hydrograph"
        xlabel, ylabel, rlabel = "Time Step (dt = 6 h)", "Flow (m3/s)", "Rainfall (mm)"

    fig, ax = plt.subplots(figsize=(9, 4.5), dpi=120)
    ax.plot(xs, obs, color="#1f77b4", lw=1.8, label=lbl_obs)
    ax.plot(xs, sim, color="#d62728", lw=1.6, ls="--", label=lbl_sim)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(alpha=0.2)

    handles, labels = ax.get_legend_handles_labels()
    if overlay and any(not math.isnan(value) for value in rain):
        ax_right = ax.twinx()
        ax_right.bar(xs, rain, width=0.6, color="#6baed6", alpha=0.35, label=lbl_rain)
        ax_right.set_ylabel(rlabel)
        handles_right, labels_right = ax_right.get_legend_handles_labels()
        handles += handles_right
        labels += labels_right
    ax.legend(handles, labels, loc="upper right", fontsize=8)

    fig.tight_layout()
    buffer = io.BytesIO()
    fig.savefig(buffer, format=fmt, bbox_inches="tight")
    plt.close(fig)
    return buffer.getvalue()


def _render_ensemble_fan(payload: dict[str, Any]) -> bytes:
    bands = payload.get("bands", [])
    risk = payload.get("risk", {})
    xs = [int(b["step"]) for b in bands]
    p05 = [float(b["p05"]) for b in bands]
    p25 = [float(b["p25"]) for b in bands]
    p50 = [float(b["p50"]) for b in bands]
    p75 = [float(b["p75"]) for b in bands]
    p95 = [float(b["p95"]) for b in bands]
    obs = [
        math.nan if b.get("q_obs") is None else float(b["q_obs"]) for b in bands
    ]
    warn_flow = float(risk.get("warning_flow", 500.0))
    guar_flow = float(risk.get("guarantee_flow", 900.0))

    if _HAS_CJK_FONT:
        l90 = "90% 情景分位区间 (P5–P95)"
        l50 = "50% 情景分位区间 (P25–P75)"
        lp50 = "中位数 (P50)"
        lobs = "基准实测流量"
        lw, lg = f"警戒流量 ({warn_flow:.0f} m³/s)", f"保证流量 ({guar_flow:.0f} m³/s)"
        title = (
            f"集合预报情景分位区间扇形图（{payload['ensemble_id']}，"
            f"{payload['member_count']} 情景）"
        )
        xlabel, ylabel = "时段序号（Δt = 6 h）", "流量 (m³/s)"
    else:
        l90 = "90% Scenario Quantile Band (P5-P95)"
        l50 = "50% Scenario Quantile Band (P25-P75)"
        lp50 = "Median (P50)"
        lobs = "Observed Q"
        lw, lg = f"Warning ({warn_flow:.0f} m3/s)", f"Guarantee ({guar_flow:.0f} m3/s)"
        title = (
            f"Ensemble Scenario Quantile Band ({payload['ensemble_id']}, "
            f"{payload['member_count']} members)"
        )
        xlabel, ylabel = "Time Step (dt = 6 h)", "Flow (m3/s)"

    fig, ax = plt.subplots(figsize=(9.5, 4.8), dpi=130)
    ax.fill_between(xs, p05, p95, color="#93c5fd", alpha=0.45, label=l90)
    ax.fill_between(xs, p25, p75, color="#3b82f6", alpha=0.35, label=l50)
    ax.plot(xs, p50, color="#1d4ed8", lw=2.0, label=lp50)
    if any(not math.isnan(v) for v in obs):
        ax.plot(xs, obs, color="#111827", lw=1.6, ls=":", label=lobs)
    ax.axhline(warn_flow, color="#d97706", ls="--", lw=1.2, label=lw)
    ax.axhline(guar_flow, color="#dc2626", ls="--", lw=1.2, label=lg)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(alpha=0.2)
    ax.legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", bbox_inches="tight")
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
def read_schemes(
    include_archived: bool = Query(default=False, description="是否包含已归档方案"),
) -> dict[str, Any]:
    return {"items": list_schemes(include_archived=include_archived)}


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


@app.delete(
    "/api/v1/schemes/{scheme_id}",
    responses={
        400: {"description": "当前激活方案禁止删除"},
        404: {"description": "方案不存在"},
    },
    tags=["schemes"],
    summary="归档（逻辑删除）非激活方案（M4）",
)
def delete_scheme(scheme_id: str) -> dict[str, Any]:
    return archive_scheme(scheme_id)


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


@app.post(
    "/api/v1/corrections/run",
    responses={
        400: {"description": "参数不合法"},
        404: {"description": "场次或方案不存在"},
    },
    tags=["corrections"],
    summary="运行实时滚动校正（O1）",
)
def corrections_run(payload: CorrectionRequest) -> dict[str, Any]:
    return run_realtime_correction(
        event_id=payload.event_id,
        scheme_id=payload.scheme_id,
        gain=payload.gain,
        lead_steps=payload.lead_steps,
        state_bias_scale=payload.state_bias_scale,
        operator=payload.operator,
    )


@app.get("/api/v1/alerts", tags=["alerts"], summary="查询超警记录与推送回执（O2）")
def read_alerts(
    repo: RepoDependency,
    forecast_id: str | None = None,
    level: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    return list_alerts_and_notifications(
        repo, forecast_id=forecast_id, level=level, limit=limit
    )


@app.post(
    "/api/v1/alerts/{forecast_id}/notify",
    responses={
        400: {"description": "预报未触发超警"},
        404: {"description": "预报不存在"},
    },
    tags=["alerts"],
    summary="手动补发/测试预警推送（O2）",
)
def notify_alerts(
    forecast_id: str, payload: AlertNotifyRequest, repo: RepoDependency
) -> dict[str, Any]:
    return notify_forecast_alerts(repo, forecast_id, webhook_url=payload.webhook_url)


@app.post(
    "/api/v1/ensembles",
    status_code=201,
    tags=["ensembles"],
    summary="运行 15 情景并行集合预报（O3）",
)
def create_ensemble(payload: EnsembleCreateRequest) -> dict[str, Any]:
    return run_ensemble_forecast(
        scheme_id=payload.scheme_id,
        max_workers=payload.max_workers,
        operator=payload.operator,
    )


@app.get("/api/v1/ensembles", tags=["ensembles"], summary="列出历史集合预报（O3）")
def read_ensembles(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    return {"items": list_ensemble_forecasts(limit=limit)}


@app.get(
    "/api/v1/ensembles/{ensemble_id}",
    responses={404: {"description": "集合预报不存在"}},
    tags=["ensembles"],
    summary="按编号读取集合预报（O3）",
)
def read_ensemble(ensemble_id: str) -> dict[str, Any]:
    result = get_ensemble_forecast(ensemble_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"集合预报不存在: {ensemble_id}")
    return result


@app.get(
    "/api/v1/ensembles/{ensemble_id}/fan.png",
    responses={404: {"description": "集合预报不存在"}},
    tags=["ensembles"],
    summary="渲染集合预报情景分位区间扇形图 PNG（O3）",
)
def ensemble_fan_png(ensemble_id: str) -> Response:
    result = get_ensemble_forecast(ensemble_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"集合预报不存在: {ensemble_id}")
    return Response(content=_render_ensemble_fan(result), media_type="image/png")


@app.post(
    "/api/v1/qc/patrol",
    tags=["ingestion"],
    summary="触发 UC5 自动数据质量巡检（异常隔离并告警）",
)
def trigger_qc_patrol() -> dict[str, Any]:
    return run_qc_patrol(operator="api")


@app.get(
    "/api/v1/qc/patrols",
    tags=["ingestion"],
    summary="查询历史自动质量巡检记录（UC5）",
)
def list_qc_patrol_items(
    repo: RepoDependency,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    return {"items": repo.list_qc_patrols(limit=limit)}


@app.post(
    "/api/v1/scheduler/trigger",
    status_code=201,
    tags=["forecasts"],
    summary="触发一次 M2 自主定时起报",
)
def trigger_scheduled_forecast(
    event_id: str | None = Query(default=None, description="可选指定场次"),
) -> dict[str, Any]:
    return run_scheduled_forecast(event_id=event_id, operator="scheduler-manual")
