-- 青河流域洪水预报系统：仓储层 SQLite 模式（幂等，可重复执行）。

CREATE TABLE IF NOT EXISTS raw_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    received_at TEXT NOT NULL,
    source_uri TEXT,
    sha256 TEXT,
    payload_text TEXT,
    quality_flag INTEGER,
    issues_json TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT,
    timestamp TEXT,
    station_rain_json TEXT,
    areal_p REAL,
    em REAL,
    q_obs REAL,
    thiessen_recalc REAL,
    quality_flag INTEGER,
    raw_id INTEGER
);

CREATE TABLE IF NOT EXISTS schemes (
    scheme_id TEXT PRIMARY KEY,
    model_version TEXT,
    param_version TEXT,
    basin_config TEXT,
    created_at TEXT,
    active INTEGER DEFAULT 0,
    archived INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS forecasts (
    forecast_id TEXT PRIMARY KEY,
    event_id TEXT,
    scheme_id TEXT,
    model_version TEXT,
    param_version TEXT,
    status TEXT,
    created_at TEXT,
    finished_at TEXT,
    dc REAL,
    rmse REAL,
    peak_error REAL,
    time_error REAL,
    warnings_json TEXT,
    snapshot_id TEXT
);

CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    forecast_id TEXT,
    dir_path TEXT,
    input_sha256 TEXT,
    param_sha256 TEXT,
    model_version TEXT,
    initial_state_json TEXT,
    operator TEXT,
    ts_utc8 TEXT,
    signature TEXT,
    replay_ok INTEGER
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT,
    actor_role TEXT,
    operator TEXT,
    action TEXT,
    target_id TEXT,
    snapshot_id TEXT,
    signature TEXT,
    detail_json TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    forecast_id TEXT,
    level TEXT,
    threshold REAL,
    value REAL,
    ts TEXT
);

CREATE TABLE IF NOT EXISTS alert_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER,
    forecast_id TEXT,
    level TEXT,
    channel TEXT,
    target TEXT,
    status TEXT,
    message TEXT,
    response_code INTEGER,
    error TEXT,
    ts TEXT
);

CREATE TABLE IF NOT EXISTS ensembles (
    ensemble_id TEXT PRIMARY KEY,
    base_event_id TEXT,
    scheme_id TEXT,
    param_version TEXT,
    member_count INTEGER,
    exceed_warning_prob REAL,
    exceed_guarantee_prob REAL,
    result_path TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS qc_patrol_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patrol_id TEXT UNIQUE,
    scanned_files INTEGER,
    passed_files INTEGER,
    failed_files INTEGER,
    alerts_sent INTEGER,
    elapsed_ms REAL,
    detail_json TEXT,
    ts TEXT
);

CREATE INDEX IF NOT EXISTS idx_raw_events_event_id ON raw_events(event_id);
CREATE INDEX IF NOT EXISTS idx_events_event_id ON events(event_id);
CREATE INDEX IF NOT EXISTS idx_forecasts_forecast_id ON forecasts(forecast_id);
CREATE INDEX IF NOT EXISTS idx_forecasts_event_id ON forecasts(event_id);
CREATE INDEX IF NOT EXISTS idx_forecasts_status ON forecasts(status);
CREATE INDEX IF NOT EXISTS idx_snapshots_forecast_id ON snapshots(forecast_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_target_id ON audit_log(target_id);
CREATE INDEX IF NOT EXISTS idx_alerts_forecast_id ON alerts(forecast_id);
CREATE INDEX IF NOT EXISTS idx_alert_notifications_forecast_id ON alert_notifications(forecast_id);
CREATE INDEX IF NOT EXISTS idx_ensembles_created_at ON ensembles(created_at);
CREATE INDEX IF NOT EXISTS idx_qc_patrol_runs_ts ON qc_patrol_runs(ts);

-- 原始报文与审计日志只增不改不删：任何 UPDATE / DELETE 均直接中止。
CREATE TRIGGER IF NOT EXISTS trg_raw_events_no_update
BEFORE UPDATE ON raw_events
BEGIN
    SELECT RAISE(ABORT, 'raw_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_raw_events_no_delete
BEFORE DELETE ON raw_events
BEGIN
    SELECT RAISE(ABORT, 'raw_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
