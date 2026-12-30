"""防汛特征值越限判定与预警通知闭环（O2）。

阈值只从 basin 配置读取；分级按运维手册“就高不就低”：达到保证流量记 P0，
仅达到警戒流量记 P1，未达警戒流量不产生告警。推送遵循“先落库、再外发”原则，
外部 Webhook 异常只记失败回执，绝不阻断主预报流程。
"""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any

import httpx

from ..core.config import load_basin_config, load_mechanics_config
from .replay_core import utc8_now

logger = logging.getLogger(__name__)

_LEVELS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "guarantee_flow",
        "P0",
        "保证流量",
        "guarantee_water_level",
        "立即启动应急响应，通知防汛指挥部并加密会商。",
    ),
    (
        "warning_flow",
        "P1",
        "警戒流量",
        "warning_water_level",
        "发布预警并加强值守，持续关注来水与水位变化。",
    ),
)


def threshold_alerts(peak: float, business: Mapping[str, Any]) -> list[dict[str, Any]]:
    """返回本次预报洪峰对应的越限告警；最多一条，取最高级别。"""
    value = float(peak)
    for key, level, label, _wl_key, _advice in _LEVELS:
        threshold = float(business[key])
        if value >= threshold:
            return [
                {
                    "type": "threshold",
                    "level": level,
                    "threshold": threshold,
                    "value": value,
                    "reason": (
                        f"预报洪峰 {value:.1f} m³/s 达到{label} {threshold:.0f} m³/s"
                    ),
                }
            ]
    return []


def _meta_for_level(level: str, business: Mapping[str, Any]) -> tuple[str, float | None, str]:
    for _key, lv, label, wl_key, advice in _LEVELS:
        if lv == level:
            wl = business.get(wl_key)
            return label, (None if wl is None else float(wl)), advice
    return "超警", None, "请关注预报过程线并加强值守。"


def build_alert_payload(
    forecast_id: str,
    event_id: str,
    alert: Mapping[str, Any],
    business_cfg: Mapping[str, Any],
) -> dict[str, Any]:
    """构建标准中文预警通知报文（区分防汛超警与 UC5 质控巡检异常）。"""
    level = str(alert["level"])
    if alert.get("type") == "qc_patrol":
        reason = str(alert.get("reason") or f"巡检 {forecast_id} 发现异常数据批次")
        return {
            "title": f"[{level}] 青河数据质控巡检发现异常批次",
            "forecast_id": forecast_id,
            "event_id": event_id,
            "level": level,
            "peak_flow": None,
            "threshold_flow": None,
            "water_level_m": None,
            "advice": "异常文件已隔离至 quarantine 目录，请值班人员核查原始报文并补录正确数据。",
            "summary": reason,
            "ts": utc8_now(),
        }
    threshold = float(alert["threshold"])
    peak = float(alert["value"])
    label, water_level, advice = _meta_for_level(level, business_cfg)
    title = f"[{level}] 青河水文站预报洪峰超{label}"
    summary = (
        f"场次 {event_id} 预报 {forecast_id} 洪峰 {peak:.1f} m³/s，"
        f"达到{label} {threshold:.0f} m³/s"
        + (f"（对应水位 {water_level:.1f} m）" if water_level is not None else "")
        + f"。建议：{advice}"
    )
    return {
        "title": title,
        "forecast_id": forecast_id,
        "event_id": event_id,
        "level": level,
        "peak_flow": peak,
        "threshold_flow": threshold,
        "water_level_m": water_level,
        "advice": advice,
        "summary": summary,
        "ts": utc8_now(),
    }


def dispatch_alert_notifications(
    repo: Any,
    forecast_id: str,
    event_id: str,
    alerts: list[dict[str, Any]],
    business_cfg: Mapping[str, Any],
    mech_cfg: Mapping[str, Any],
    webhook_url: str | None = None,
) -> list[dict[str, Any]]:
    """按配置向站内日志与 Webhook 通道投递预警并记录回执。"""
    notif_cfg = mech_cfg.get("notifications", {})
    if not notif_cfg.get("enabled", True) or not alerts:
        return []

    env_name = str(notif_cfg.get("webhook_url_env", "QINGHE_ALERT_WEBHOOK"))
    target_url = (webhook_url or os.environ.get(env_name) or "").strip()
    timeout_sec = float(notif_cfg.get("timeout_sec", 3.0))
    channels = list(notif_cfg.get("channels", ["inbox_log", "webhook"]))

    receipts: list[dict[str, Any]] = []
    for alert in alerts:
        alert_id = alert.get("alert_id")
        payload = build_alert_payload(forecast_id, event_id, alert, business_cfg)
        ts = payload["ts"]

        if "inbox_log" in channels:
            logger.warning("%s %s", payload["title"], payload["summary"])
            nid = repo.insert_notification(
                alert_id=alert_id,
                forecast_id=forecast_id,
                level=payload["level"],
                channel="inbox_log",
                target="local-duty-inbox",
                status="sent",
                message=payload["summary"],
                response_code=200,
                error=None,
                ts=ts,
            )
            receipts.append(
                {
                    "id": nid,
                    "channel": "inbox_log",
                    "target": "local-duty-inbox",
                    "status": "sent",
                    "response_code": 200,
                    "error": None,
                    "ts": ts,
                }
            )

        if "webhook" in channels:
            if not target_url:
                msg = f"未配置 Webhook 地址（环境变量 {env_name} 或请求参数）"
                nid = repo.insert_notification(
                    alert_id=alert_id,
                    forecast_id=forecast_id,
                    level=payload["level"],
                    channel="webhook",
                    target="",
                    status="skipped",
                    message=msg,
                    response_code=None,
                    error=None,
                    ts=ts,
                )
                receipts.append(
                    {
                        "id": nid,
                        "channel": "webhook",
                        "target": "",
                        "status": "skipped",
                        "response_code": None,
                        "error": None,
                        "ts": ts,
                    }
                )
            else:
                status = "sent"
                code: int | None = None
                err: str | None = None
                try:
                    resp = httpx.post(target_url, json=payload, timeout=timeout_sec)
                    code = int(resp.status_code)
                    if not (200 <= code < 300):
                        status = "failed"
                        err = f"HTTP {code}: {resp.text[:160]}"
                except Exception as exc:
                    status = "failed"
                    err = str(exc)
                nid = repo.insert_notification(
                    alert_id=alert_id,
                    forecast_id=forecast_id,
                    level=payload["level"],
                    channel="webhook",
                    target=target_url,
                    status=status,
                    message=payload["summary"],
                    response_code=code,
                    error=err,
                    ts=ts,
                )
                receipts.append(
                    {
                        "id": nid,
                        "channel": "webhook",
                        "target": target_url,
                        "status": status,
                        "response_code": code,
                        "error": err,
                        "ts": ts,
                    }
                )

    return receipts


def list_alerts_and_notifications(
    repo: Any,
    forecast_id: str | None = None,
    level: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """查询超警记录及对应通知回执。"""
    alerts = repo.list_alerts(forecast_id=forecast_id, level=level, limit=limit)
    notifications = repo.list_notifications(forecast_id=forecast_id, limit=limit)
    return {
        "alerts": alerts,
        "notifications": notifications,
        "total_alerts": len(alerts),
        "total_notifications": len(notifications),
    }


def notify_forecast_alerts(
    repo: Any,
    forecast_id: str,
    webhook_url: str | None = None,
) -> dict[str, Any]:
    """对指定预报已有超警记录执行手动补发/Webhook 测试推送。"""
    forecast = repo.get_forecast(forecast_id)
    if forecast is None:
        raise KeyError(f"预报不存在: {forecast_id}")
    rows = repo.list_alerts(forecast_id=forecast_id, limit=50)
    if not rows:
        raise ValueError(f"预报 {forecast_id} 未触发超警，无需推送")
    alerts = [
        {
            "alert_id": row["id"],
            "level": row["level"],
            "threshold": row["threshold"],
            "value": row["value"],
        }
        for row in rows
    ]
    basin_cfg = load_basin_config()
    mech_cfg = load_mechanics_config()
    receipts = dispatch_alert_notifications(
        repo,
        forecast_id,
        str(forecast["event_id"]),
        alerts,
        basin_cfg["business"],
        mech_cfg,
        webhook_url=webhook_url,
    )
    return {
        "forecast_id": forecast_id,
        "event_id": forecast["event_id"],
        "receipts": receipts,
    }
