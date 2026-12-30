"""UC5 自动数据质量巡检与 M2 自主定时起报单元测试。"""
from __future__ import annotations

import shutil
from pathlib import Path

from src.service import scheduler

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def test_qc_patrol_isolates_dirty_batch_and_alerts(isolated_repo, tmp_path):
    watch = tmp_path / "incoming"
    quarantine = tmp_path / "quarantine"
    watch.mkdir()

    shutil.copy2(DATA_DIR / "event1_正常.csv", watch / "event1_good.csv")
    shutil.copy2(DATA_DIR / "event1_负值.csv", watch / "event1_bad.csv")

    res = scheduler.run_qc_patrol(
        watch_dir=watch, quarantine_dir=quarantine, operator="pytest"
    )
    assert res["scanned_files"] == 2
    assert res["passed_files"] == 1
    assert res["failed_files"] == 1
    assert res["alerts_sent"] == 1

    # 正常文件入库并移至 processed，异常文件隔离至 quarantine
    assert (watch / "processed" / "event1_good.csv").is_file()
    assert (quarantine / "event1_bad.csv").is_file()
    assert len(isolated_repo.get_event_rows("event1")) == 40

    # 异常批次已留档 raw_events、触发 P1 告警与通知回执、写入巡检台账
    raws = isolated_repo.list_raw_events("event1")
    assert len(raws) == 2
    alerts = isolated_repo.list_alerts(forecast_id=res["patrol_id"])
    assert len(alerts) == 1 and alerts[0]["level"] == "P1"
    notifs = isolated_repo.list_notifications(forecast_id=res["patrol_id"])
    assert len(notifs) >= 1 and any(n["status"] == "sent" for n in notifs)
    patrols = isolated_repo.list_qc_patrols()
    assert len(patrols) == 1 and patrols[0]["patrol_id"] == res["patrol_id"]


def test_run_scheduled_forecast_creates_and_audits(isolated_repo):
    out = scheduler.run_scheduled_forecast(event_id="event2", operator="pytest-sched")
    assert out["status"] == "success"
    assert out["dc"] > 0.99
    audits = isolated_repo.list_audit(out["forecast_id"])
    assert any(item["action"] == "scheduled_forecast" for item in audits)
