#!/usr/bin/env python3
"""独立黄金回归入口：复算四场次 DC，打印增量，退出码 0/1。

CI 与数据包模板均通过 ``python tests/regression.py`` 调用本脚本。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.baseline import compute_current_metrics, evaluate_deltas, read_golden  # noqa: E402


def main() -> int:
    """复算并与黄金基线比较，任何一场不达标即返回 1。"""
    golden = read_golden()
    current = compute_current_metrics()
    rows, failures = evaluate_deltas(current, golden)

    print("=== 黄金回归 ===")
    for event_id, dc, delta in rows:
        print(f"  {event_id}: DC={dc:.6f}  delta={delta:+.6f}  "
              f"基线={golden['events'][event_id]['dc']:.6f}")
    if failures:
        print(f"FAIL: {len(failures)} 项回归不达标")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("PASS: 四场次 DC 与参数指纹均符合黄金基线")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
