"""SQLite 仓储实现：参数化 SQL、连接上下文提交、getter 一律返回普通 dict。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

_FORECAST_UPDATE_FIELDS = frozenset(
    {
        "status",
        "finished_at",
        "dc",
        "rmse",
        "peak_error",
        "time_error",
        "warnings_json",
        "snapshot_id",
    }
)

_EVENT_INSERT_SQL = (
    "INSERT INTO events (event_id, timestamp, station_rain_json, areal_p, em, "
    "q_obs, thiessen_recalc, quality_flag, raw_id) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def _now() -> str:
    """返回带 UTC+8 偏移的 ISO 8601 时间戳。"""
    return datetime.now(timezone(timedelta(hours=8))).isoformat()


def _cell(value: Any) -> Any:
    """把外部数据归一化为 sqlite3 可直接绑定的标量或 JSON 文本。"""
    if value is None or isinstance(value, str | int | float):
        return value
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, ensure_ascii=False)
    if hasattr(value, "item"):  # numpy 标量
        return value.item()
    return str(value)


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in row:
            return row[key]
    return None


class Repository:
    """仓储门面；同一实例复用一个 sqlite3 连接。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    def initialize(self) -> None:
        """执行 schema.sql；全部对象均为 IF NOT EXISTS，并兼容老库缺失字段。"""
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        with self._conn:
            self._conn.executescript(schema)
            cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(schemes)").fetchall()
            }
            if "archived" not in cols:
                self._conn.execute(
                    "ALTER TABLE schemes ADD COLUMN archived INTEGER DEFAULT 0"
                )

    def insert_raw_event(
        self,
        event_id: str,
        source_uri: str,
        payload_text: str,
        sha256: str,
        quality_flag: int,
        issues_json: str,
    ) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO raw_events (event_id, received_at, source_uri, sha256, "
                "payload_text, quality_flag, issues_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    event_id,
                    _now(),
                    source_uri,
                    sha256,
                    payload_text,
                    quality_flag,
                    issues_json,
                ),
            )
            return int(cur.lastrowid)

    def insert_event_rows(self, event_id: str, rows: list[dict], raw_id: int) -> int:
        """按场次整体替写逐时段数据；行字典既可用英文列名，也可用中文列名。

        ``events`` 是派生表，重复摄取同一场次时先清空该场次再写入，保证
        "一场 40 行"的假设不被重复导入破坏；原始报文另存 ``raw_events``
        （append-only），不会被这里删除。
        """
        payload: list[tuple[Any, ...]] = []
        for row in rows:
            station = _first(row, "station_rain_json", "station_rain")
            if station is None:
                station = {k: v for k, v in row.items() if k.startswith("P_")}
            payload.append(
                (
                    event_id,
                    _cell(_first(row, "timestamp", "时间", "time")),
                    _cell(station),
                    _cell(_first(row, "areal_p", "面雨量P(mm)")),
                    _cell(_first(row, "em", "蒸发皿EM(mm)")),
                    _cell(_first(row, "q_obs", "实测流量Q(m3/s)")),
                    _cell(_first(row, "thiessen_recalc", "thiessen")),
                    _cell(_first(row, "quality_flag")),
                    raw_id,
                )
            )
        with self._conn:
            self._conn.execute("DELETE FROM events WHERE event_id = ?", (event_id,))
            if payload:
                self._conn.executemany(_EVENT_INSERT_SQL, payload)
        return len(payload)

    def get_event_rows(self, event_id: str) -> list[dict]:
        cur = self._conn.execute(
            "SELECT * FROM events WHERE event_id = ? ORDER BY id", (event_id,)
        )
        return [dict(row) for row in cur.fetchall()]

    def save_scheme(
        self,
        scheme_id: str,
        model_version: str,
        param_version: str,
        basin_config: str,
        active: bool = False,
    ) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO schemes (scheme_id, model_version, param_version, "
                "basin_config, created_at, active, archived) VALUES (?, ?, ?, ?, ?, ?, 0) "
                "ON CONFLICT(scheme_id) DO UPDATE SET "
                "model_version = excluded.model_version, "
                "param_version = excluded.param_version, "
                "basin_config = excluded.basin_config, "
                "active = excluded.active, "
                "archived = 0",
                (
                    scheme_id,
                    model_version,
                    param_version,
                    basin_config,
                    _now(),
                    int(active),
                ),
            )

    def get_scheme(self, scheme_id: str) -> dict | None:
        """按编号查询方案（包含已归档方案，供历史回放追溯）。"""
        cur = self._conn.execute(
            "SELECT * FROM schemes WHERE scheme_id = ?", (scheme_id,)
        )
        row = cur.fetchone()
        return dict(row) if row is not None else None

    def list_schemes(self, include_archived: bool = False) -> list[dict]:
        if include_archived:
            cur = self._conn.execute("SELECT * FROM schemes ORDER BY scheme_id")
        else:
            cur = self._conn.execute(
                "SELECT * FROM schemes WHERE COALESCE(archived, 0) = 0 ORDER BY scheme_id"
            )
        return [dict(row) for row in cur.fetchall()]

    def activate_scheme(self, scheme_id: str) -> None:
        """事务内先全部停用，再激活目标；未知或已归档方案抛 ValueError。"""
        with self._conn:
            cur = self._conn.execute(
                "SELECT COALESCE(archived, 0) AS archived FROM schemes WHERE scheme_id = ?",
                (scheme_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"未知方案: {scheme_id}")
            if int(row["archived"]) == 1:
                raise ValueError(f"方案已归档，不可激活: {scheme_id}")
            self._conn.execute("UPDATE schemes SET active = 0 WHERE active <> 0")
            self._conn.execute(
                "UPDATE schemes SET active = 1 WHERE scheme_id = ?", (scheme_id,)
            )

    def archive_scheme(self, scheme_id: str) -> dict:
        """归档（逻辑删除）非激活方案，保留元数据供历史预报重放。"""
        with self._conn:
            cur = self._conn.execute(
                "SELECT * FROM schemes WHERE scheme_id = ?", (scheme_id,)
            )
            row = cur.fetchone()
            if row is None:
                raise KeyError(f"未知方案: {scheme_id}")
            if int(row["active"] or 0) == 1:
                raise ValueError("不能删除当前激活方案，请先切换到其他方案")
            self._conn.execute(
                "UPDATE schemes SET archived = 1, active = 0 WHERE scheme_id = ?",
                (scheme_id,),
            )
            updated = self._conn.execute(
                "SELECT * FROM schemes WHERE scheme_id = ?", (scheme_id,)
            ).fetchone()
            return dict(updated)

    def get_active_scheme(self) -> dict | None:
        cur = self._conn.execute(
            "SELECT * FROM schemes WHERE active = 1 AND COALESCE(archived, 0) = 0 "
            "ORDER BY scheme_id LIMIT 1"
        )
        row = cur.fetchone()
        return dict(row) if row is not None else None

    def create_forecast(
        self,
        forecast_id: str,
        event_id: str,
        scheme_id: str,
        model_version: str,
        param_version: str,
        status: str = "queued",
    ) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO forecasts (forecast_id, event_id, scheme_id, model_version, "
                "param_version, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    forecast_id,
                    event_id,
                    scheme_id,
                    model_version,
                    param_version,
                    status,
                    _now(),
                ),
            )

    def update_forecast(self, forecast_id: str, **fields: Any) -> None:
        unknown = set(fields) - _FORECAST_UPDATE_FIELDS
        if unknown:
            raise ValueError(f"不允许更新的预报字段: {sorted(unknown)}")
        if not fields:
            return
        assignments = ", ".join(f"{name} = ?" for name in fields)
        params = tuple(fields[name] for name in fields)
        with self._conn:
            self._conn.execute(
                f"UPDATE forecasts SET {assignments} WHERE forecast_id = ?",
                (*params, forecast_id),
            )

    def get_forecast(self, forecast_id: str) -> dict | None:
        cur = self._conn.execute(
            "SELECT * FROM forecasts WHERE forecast_id = ?", (forecast_id,)
        )
        row = cur.fetchone()
        return dict(row) if row is not None else None

    def list_forecasts(
        self,
        event_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        clauses: list[str] = []
        params: list[Any] = []
        if event_id is not None:
            clauses.append("event_id = ?")
            params.append(event_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn:
            total = self._conn.execute(
                f"SELECT COUNT(*) FROM forecasts{where}", params
            ).fetchone()[0]
            cur = self._conn.execute(
                f"SELECT * FROM forecasts{where} "
                "ORDER BY created_at DESC, forecast_id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            )
            items = [dict(row) for row in cur.fetchall()]
        return items, int(total)

    def save_snapshot(
        self,
        snapshot_id: str,
        forecast_id: str,
        dir_path: str,
        input_sha256: str,
        param_sha256: str,
        model_version: str,
        initial_state_json: str,
        operator: str,
        ts_utc8: str,
        signature: str,
    ) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO snapshots (snapshot_id, forecast_id, dir_path, input_sha256, "
                "param_sha256, model_version, initial_state_json, operator, ts_utc8, "
                "signature) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot_id,
                    forecast_id,
                    dir_path,
                    input_sha256,
                    param_sha256,
                    model_version,
                    initial_state_json,
                    operator,
                    ts_utc8,
                    signature,
                ),
            )

    def get_snapshot(self, forecast_id: str) -> dict | None:
        cur = self._conn.execute(
            "SELECT * FROM snapshots WHERE forecast_id = ? "
            "ORDER BY rowid DESC LIMIT 1",
            (forecast_id,),
        )
        row = cur.fetchone()
        return dict(row) if row is not None else None

    def append_audit(
        self,
        ts: str,
        actor_role: str,
        operator: str,
        action: str,
        target_id: str,
        snapshot_id: str | None,
        signature: str,
        detail_json: str,
    ) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO audit_log (ts, actor_role, operator, action, target_id, "
                "snapshot_id, signature, detail_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts,
                    actor_role,
                    operator,
                    action,
                    target_id,
                    snapshot_id,
                    signature,
                    detail_json,
                ),
            )
            return int(cur.lastrowid)

    def list_audit(self, target_id: str) -> list[dict]:
        cur = self._conn.execute(
            "SELECT * FROM audit_log WHERE target_id = ? ORDER BY id", (target_id,)
        )
        return [dict(row) for row in cur.fetchall()]

    def insert_alert(
        self,
        forecast_id: str,
        level: str,
        threshold: float,
        value: float,
        ts: str,
    ) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO alerts (forecast_id, level, threshold, value, ts) "
                "VALUES (?, ?, ?, ?, ?)",
                (forecast_id, level, threshold, value, ts),
            )
            return int(cur.lastrowid)

    def list_alerts(
        self,
        forecast_id: str | None = None,
        level: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if forecast_id is not None:
            clauses.append("forecast_id = ?")
            params.append(forecast_id)
        if level is not None:
            clauses.append("level = ?")
            params.append(level)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = self._conn.execute(
            f"SELECT * FROM alerts{where} ORDER BY id DESC LIMIT ?",
            (*params, limit),
        )
        return [dict(row) for row in cur.fetchall()]

    def insert_notification(
        self,
        alert_id: int | None,
        forecast_id: str,
        level: str,
        channel: str,
        target: str,
        status: str,
        message: str,
        response_code: int | None = None,
        error: str | None = None,
        ts: str | None = None,
    ) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO alert_notifications (alert_id, forecast_id, level, channel, "
                "target, status, message, response_code, error, ts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    alert_id,
                    forecast_id,
                    level,
                    channel,
                    target,
                    status,
                    message,
                    response_code,
                    error,
                    ts or _now(),
                ),
            )
            return int(cur.lastrowid)

    def list_notifications(
        self,
        forecast_id: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        if forecast_id is not None:
            cur = self._conn.execute(
                "SELECT * FROM alert_notifications WHERE forecast_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (forecast_id, limit),
            )
        else:
            cur = self._conn.execute(
                "SELECT * FROM alert_notifications ORDER BY id DESC LIMIT ?",
                (limit,),
            )
        return [dict(row) for row in cur.fetchall()]

    def save_ensemble(
        self,
        ensemble_id: str,
        base_event_id: str,
        scheme_id: str,
        param_version: str,
        member_count: int,
        exceed_warning_prob: float,
        exceed_guarantee_prob: float,
        result_path: str,
        created_at: str | None = None,
    ) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO ensembles (ensemble_id, base_event_id, scheme_id, "
                "param_version, member_count, exceed_warning_prob, "
                "exceed_guarantee_prob, result_path, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(ensemble_id) DO UPDATE SET "
                "base_event_id = excluded.base_event_id, "
                "scheme_id = excluded.scheme_id, "
                "param_version = excluded.param_version, "
                "member_count = excluded.member_count, "
                "exceed_warning_prob = excluded.exceed_warning_prob, "
                "exceed_guarantee_prob = excluded.exceed_guarantee_prob, "
                "result_path = excluded.result_path, "
                "created_at = excluded.created_at",
                (
                    ensemble_id,
                    base_event_id,
                    scheme_id,
                    param_version,
                    member_count,
                    exceed_warning_prob,
                    exceed_guarantee_prob,
                    result_path,
                    created_at or _now(),
                ),
            )

    def get_ensemble(self, ensemble_id: str) -> dict | None:
        cur = self._conn.execute(
            "SELECT * FROM ensembles WHERE ensemble_id = ?", (ensemble_id,)
        )
        row = cur.fetchone()
        return dict(row) if row is not None else None

    def list_ensembles(self, limit: int = 20) -> list[dict]:
        cur = self._conn.execute(
            "SELECT * FROM ensembles ORDER BY created_at DESC, ensemble_id DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in cur.fetchall()]

    def list_raw_events(self, event_id: str | None = None, limit: int = 50) -> list[dict]:
        if event_id is not None:
            cur = self._conn.execute(
                "SELECT id, event_id, received_at, source_uri, sha256, quality_flag, issues_json "
                "FROM raw_events WHERE event_id = ? ORDER BY id DESC LIMIT ?",
                (event_id, limit),
            )
        else:
            cur = self._conn.execute(
                "SELECT id, event_id, received_at, source_uri, sha256, quality_flag, issues_json "
                "FROM raw_events ORDER BY id DESC LIMIT ?",
                (limit,),
            )
        return [dict(row) for row in cur.fetchall()]

    def save_qc_patrol(
        self,
        patrol_id: str,
        scanned_files: int,
        passed_files: int,
        failed_files: int,
        alerts_sent: int,
        elapsed_ms: float,
        detail_json: str,
        ts: str | None = None,
    ) -> int:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO qc_patrol_runs (patrol_id, scanned_files, passed_files, "
                "failed_files, alerts_sent, elapsed_ms, detail_json, ts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    patrol_id,
                    scanned_files,
                    passed_files,
                    failed_files,
                    alerts_sent,
                    elapsed_ms,
                    detail_json,
                    ts or _now(),
                ),
            )
            return int(cur.lastrowid)

    def list_qc_patrols(self, limit: int = 20) -> list[dict]:
        cur = self._conn.execute(
            "SELECT * FROM qc_patrol_runs ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [dict(row) for row in cur.fetchall()]

    def close(self) -> None:
        self._conn.close()
