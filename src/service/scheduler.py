"""定时巡检：每 300 秒处理一次 queued 预报；导入时不会自动启动。"""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from .forecast import create_forecast
from .replay_core import LazyRepository

repo = LazyRepository()

_logger = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None
_scanning = False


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


def start_scheduler() -> None:
    """幂等启动后台调度器。"""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return
    _scheduler = BackgroundScheduler()
    _scheduler.add_job(
        _scan_queued,
        trigger=IntervalTrigger(seconds=300),
        id="qinghe-queued-forecast",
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
