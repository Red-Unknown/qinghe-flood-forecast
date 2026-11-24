"""event4 隔离守卫：率定/核心/服务源码禁止出现检验场次字面量。

扫描范围：scripts/calibrate.py、scripts/experiments.py、src/core/**/*.py、
src/service/**/*.py。白名单文件另行列出；同时校验 basin.yaml 的率定白名单。
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "event" + "4"
WHITELIST = frozenset({
    "src/cli/evaluate.py",
    "configs/basin.yaml",
    "tests",
    "scripts/baseline.py",
    "scripts/check_event4_isolation.py",
    "src/core/config.py",
})
EXPECTED_CALIBRATION = ["event1", "event2", "event3"]


def _scan_targets() -> list[Path]:
    targets = [ROOT / "scripts" / "calibrate.py", ROOT / "scripts" / "experiments.py"]
    targets.extend(sorted((ROOT / "src" / "core").rglob("*.py")))
    targets.extend(sorted((ROOT / "src" / "service").rglob("*.py")))
    return [path for path in targets if path.is_file()]


def scan_for_token() -> list[str]:
    """返回所有违规命中，格式为 相对路径:行号: 源码行。"""
    hits: list[str] = []
    for path in _scan_targets():
        relative = path.relative_to(ROOT).as_posix()
        if relative in WHITELIST or relative.split("/")[0] in WHITELIST:
            continue
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if TOKEN in line:
                hits.append(f"{relative}:{line_no}: {line.strip()}")
    return hits


def check_calibration_whitelist() -> list[str]:
    """校验配置中的率定白名单严格为 event1/event2/event3。"""
    path = ROOT / "configs" / "basin.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    actual = cfg["data_source"]["calibration"]
    if actual != EXPECTED_CALIBRATION:
        return [
            f"configs/basin.yaml: 率定白名单应为 {EXPECTED_CALIBRATION}，实际为 {actual}"
        ]
    return []


def main() -> int:
    """打印检查结果，存在命中或白名单错误时返回 1。"""
    config_errors = check_calibration_whitelist()
    token_hits = scan_for_token()
    for item in config_errors:
        print(f"[FAIL] {item}")
    for item in token_hits:
        print(f"[FAIL] 检验场次字面量泄漏: {item}")
    if not config_errors and not token_hits:
        print("[PASS] 率定白名单正确，率定/核心/服务源码未出现检验场次字面量")
        return 0
    print(f"[FAIL] 共 {len(config_errors) + len(token_hits)} 处不合规")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
