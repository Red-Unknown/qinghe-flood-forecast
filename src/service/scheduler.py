"""定时任务调度：queued 预报补跑、UC5 自动数据质量巡检、M2 自主定时起报。

导入本模块不会自动启动后台线程；须由 FastAPI lifespan 显式调用
``start_scheduler()``。所有周期与目录均从 ``configs/mechanics.yaml`` 读取。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from ..core.config import load_basin_config, load_mechanics_config
from . import ingest_service
from .alerts import dispatch_alert_notifications
from .forecast import create_forecast
from .pipeline import _frame_from_rows, check_frame_series
from .replay_core import LazyRepository, resolve_path, utc8_now

repo = LazyRepository()

_logger = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None
_scanning = False
_patrolling = False

_EVENT_STEM_RE = re.compile(r"^(event\d+)")


def _infer_event_id(csv_path: Path) -> str:
    match = _EVENT_STEM_RE.match(csv_path.stem)
    return match.group(1) if match else csv_path.stem


def _scan_queued() -> None:
    """巡检并补全 queued 预报；_scanning 防止任务重入。"""
    global _scanning
    if _scanning:
        return
    _scanning = True
    try:
        queued, _ = repo.list_forecasts(status="queued")
        for row in queued:
            # 必须复用原编号：create_forecast 已预置 queued 行时跳过插入，
            # 否则每轮巡检都会新建一条记录，原行永远停在 queued。
            outcome = create_forecast(
                row["event_id"],
                scheme_id=row["scheme_id"],
                operator="scheduler",
                forecast_id=row["forecast_id"],
            )
            if outcome["status"] != "success":
                _logger.warning("巡检预报失败 %s: %s", row["forecast_id"], outcome["error"])
    except Exception:  # noqa: BLE001 - 后台任务不得因单次异常退出
        _logger.exception("巡检 queued 预报时发生异常")
    finally:
        _scanning = False


def run_qc_patrol(
    watch_dir: str | Path | None = None,
    quarantine_dir: str | Path | None = None,
    operator: str = "scheduler",
) -> dict[str, Any]:
    """UC5 自动数据质量巡检：扫描待入库批次，隔离异常文件并 5 分钟内告警。"""
    t0 = time.perf_counter()
    basin_cfg = load_basin_config()
    mech_cfg = load_mechanics_config()
    sched_cfg = mech_cfg.get("scheduler", {})

    incoming = resolve_path(watch_dir or sched_cfg.get("qc_watch_dir", "data/incoming"))
    quarantine = resolve_path(
        quarantine_dir or sched_cfg.get("qc_quarantine_dir", "data/quarantine")
    )
    processed = incoming / "processed"
    incoming.mkdir(parents=True, exist_ok=True)
    quarantine.mkdir(parents=True, exist_ok=True)
    processed.mkdir(parents=True, exist_ok=True)

    patrol_id = f"patrol-{uuid.uuid4().hex[:10]}"
    ts = utc8_now()
    passed_items: list[dict[str, Any]] = []
    failed_items: list[dict[str, Any]] = []
    db_issues: list[dict[str, Any]] = []
    alerts_sent = 0

    csv_files = sorted(p for p in incoming.iterdir() if p.is_file() and p.suffix.lower() == ".csv")
    # 确保 ingest_service 与 scheduler 在测试中共享同一 repo 实例
    prev_ingest_repo = ingest_service.repo
    ingest_service.repo = repo
    try:
        for csv_file in csv_files:
            event_id = _infer_event_id(csv_file)
            try:
                res = ingest_service.ingest_event(event_id, str(csv_file), strict=True)
                dest = processed / csv_file.name
                shutil.move(str(csv_file), str(dest))
                passed_items.append(
                    {
                        "file": csv_file.name,
                        "event_id": event_id,
                        "rows": res["rows"],
                        "raw_id": res["raw_id"],
                        "moved_to": str(dest.name),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - 单批次异常必须隔离并继续巡检
                dest = quarantine / csv_file.name
                shutil.move(str(csv_file), str(dest))
                reason = str(exc).splitlines()[0][:240]
                failed_items.append(
                    {
                        "file": csv_file.name,
                        "event_id": event_id,
                        "error": reason,
                        "quarantined_to": str(dest.name),
                    }
                )
                alert_id = repo.insert_alert(
                    patrol_id, "P1", 0.0, 1.0, ts
                )
                alert_obj = {
                    "alert_id": alert_id,
                    "type": "qc_patrol",
                    "level": "P1",
                    "threshold": 0.0,
                    "value": 1.0,
                    "reason": f"UC5 巡检发现异常批次 {csv_file.name}（{event_id}）：{reason}",
                }
                dispatch_alert_notifications(
                    repo,
                    patrol_id,
                    event_id,
                    [alert_obj],
                    basin_cfg["business"],
                    mech_cfg,
                )
                alerts_sent += 1
    finally:
        ingest_service.repo = prev_ingest_repo

    # 抽查库内已登记场次的数据连续性
    checked_events: list[str] = []
    for event_id in list(basin_cfg["data_source"].get("calibration", [])):
        rows = repo.get_event_rows(event_id)
        if not rows:
            continue
        checked_events.append(event_id)
        try:
            check_frame_series(_frame_from_rows(rows))
        except ValueError as exc:
            db_issues.append({"event_id": event_id, "error": str(exc)})

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    detail = {
        "watch_dir": str(incoming),
        "quarantine_dir": str(quarantine),
        "passed": passed_items,
        "failed": failed_items,
        "checked_db_events": checked_events,
        "db_issues": db_issues,
    }
    repo.save_qc_patrol(
        patrol_id=patrol_id,
        scanned_files=len(csv_files),
        passed_files=len(passed_items),
        failed_files=len(failed_items),
        alerts_sent=alerts_sent,
        elapsed_ms=elapsed_ms,
        detail_json=json.dumps(detail, ensure_ascii=False, sort_keys=True),
        ts=ts,
    )
    repo.append_audit(
        ts=ts,
        actor_role="system",
        operator=operator,
        action="qc_patrol",
        target_id=patrol_id,
        snapshot_id=None,
        signature="",
        detail_json=json.dumps(
            {
                "scanned": len(csv_files),
                "passed": len(passed_items),
                "failed": len(failed_items),
                "alerts_sent": alerts_sent,
                "elapsed_ms": elapsed_ms,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
    )
    return {
        "patrol_id": patrol_id,
        "scanned_files": len(csv_files),
        "passed_files": len(passed_items),
        "failed_files": len(failed_items),
        "alerts_sent": alerts_sent,
        "elapsed_ms": elapsed_ms,
        "ts": ts,
        **detail,
    }


def _patrol_job() -> None:
    global _patrolling
    if _patrolling:
        return
    _patrolling = True
    try:
        run_qc_patrol(operator="scheduler")
    except Exception:  # noqa: BLE001 - 后台任务不得因单次异常退出
        _logger.exception("UC5 自动质量巡检执行异常")
    finally:
        _patrolling = False


def run_scheduled_forecast(
    event_id: str | None = None,
    operator: str = "scheduler",
) -> dict[str, Any]:
    """M2 自主定时起报：按配置场次与激活方案直接发起一次预报并留痕。"""
    mech_cfg = load_mechanics_config()
    sched_cfg = mech_cfg.get("scheduler", {})
    target_event = event_id or str(sched_cfg.get("scheduled_event_id", "event2"))
    outcome = create_forecast(target_event, scheme_id=None, operator=operator)
    repo.append_audit(
        ts=utc8_now(),
        actor_role="system",
        operator=operator,
        action="scheduled_forecast",
        target_id=str(outcome["forecast_id"]),
        snapshot_id=outcome.get("snapshot_id"),
        signature="",
        detail_json=json.dumps(
            {
                "event_id": target_event,
                "status": outcome.get("status"),
                "dc": outcome.get("dc"),
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
    )
    return outcome


def start_scheduler() -> None:
    """幂等启动后台调度器，同时注册 queued 补跑、UC5 巡检与可选自主起报。"""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return
    mech_cfg = load_mechanics_config()
    sched_cfg = mech_cfg.get("scheduler", {})
    queued_sec = int(sched_cfg.get("queued_scan_seconds", 300))
    patrol_sec = int(sched_cfg.get("qc_patrol_seconds", 300))
    auto_fc_sec = int(sched_cfg.get("scheduled_forecast_seconds", 0))

    _scheduler = BackgroundScheduler()
    _scheduler.add_job(
        _scan_queued,
        trigger=IntervalTrigger(seconds=queued_sec),
        id="qinghe-queued-forecast",
        replace_existing=True,
    )
    _scheduler.add_job(
        _patrol_job,
        trigger=IntervalTrigger(seconds=patrol_sec),
        id="qinghe-qc-patrol",
        replace_existing=True,
    )
    if auto_fc_sec > 0:
        _scheduler.add_job(
            run_scheduled_forecast,
            trigger=IntervalTrigger(seconds=auto_fc_sec),
            id="qinghe-auto-forecast",
            replace_existing=True,
        )
    _scheduler.start()


def stop_scheduler() -> None:
    """停止并清空模块级调度器。"""
    global _scheduler
    if _scheduler is not None:
        if _scheduler.running:
            _scheduler.shutdown(wait=False)
        _scheduler = None
