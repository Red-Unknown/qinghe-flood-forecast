"""检验场次隔离：配置白名单、率定脚本运行时不读检验场次、src 泄漏扫描。"""
from __future__ import annotations

import builtins
from pathlib import Path

import numpy as np

from scripts import calibrate
from scripts.check_event4_isolation import check_calibration_whitelist, scan_for_token
from src.core.config import load_basin_config

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "event" + "4"


def test_calibration_whitelist_excludes_blind_event():
    """（输入数据：configs/basin.yaml 的 data_source 段；
    预期结果：率定白名单严格为 event1/event2/event3 且守卫脚本无告警）"""
    cfg = load_basin_config()
    assert cfg["data_source"]["calibration"] == ["event1", "event2", "event3"]
    assert check_calibration_whitelist() == []


def test_calibrate_objective_never_opens_blind_event(monkeypatch, params):
    """（输入数据：calibrate 从率定白名单加载的三场数据与当前 16 参数；
    预期结果：加载与 objective 全程不打开含检验场次字面量的路径，目标函数返回有限值）"""
    real_open = builtins.open
    real_path_open = Path.open

    def guarded_open(file, *args, **kwargs):
        if TOKEN in str(file):
            raise AssertionError(f"禁止打开检验场次文件: {file}")
        return real_open(file, *args, **kwargs)

    def guarded_path_open(self, *args, **kwargs):
        if TOKEN in str(self):
            raise AssertionError(f"禁止打开检验场次文件: {self}")
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(Path, "open", guarded_path_open)

    cfg = load_basin_config()
    events = calibrate.load_calibration_events(cfg)
    assert [event["id"] for event in events] == ["event1", "event2", "event3"]
    vector = np.array([params[name] for name in calibrate.PARAM_NAMES], dtype=float)
    score = calibrate.objective(
        vector,
        events,
        float(cfg["basin"]["u_conv"]),
        float(cfg["basin"]["dt_h"]),
    )
    assert np.isfinite(score)


def test_calibrate_resolves_event_paths_from_whitelist():
    """（输入数据：scripts/calibrate.py 源码；
    预期结果：事件路径来自 calibration 白名单且统一经 event_path 解析，守卫扫描无命中）"""
    source = (ROOT / "scripts" / "calibrate.py").read_text(encoding="utf-8")
    assert 'for event_id in ds["calibration"]' in source
    assert "event_path(event_id, cfg)" in source
    assert scan_for_token() == []


def test_only_evaluate_may_reference_blind_event_under_src():
    """（输入数据：src 目录下全部 Python 源码；
    预期结果：除获准的 src/cli/evaluate.py 外无任何模块出现检验场次字面量）"""
    found = set()
    for path in (ROOT / "src").rglob("*.py"):
        if TOKEN in path.read_text(encoding="utf-8"):
            found.add(path.relative_to(ROOT).as_posix())
    assert found <= {"src/cli/evaluate.py"}
