"""交叉校验交付文档与配置、指标、API 契约、图表文件的一致性。

数据源：configs/basin.yaml、figures/metrics.json、docs/openapi.yaml。
校验目标：README.md、docs/SRS.md、docs/REPORT.md。任一不一致返回 1。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
README = ROOT / "README.md"
SRS = DOCS / "SRS.md"
REPORT = DOCS / "REPORT.md"


def read_text(path: Path) -> str:
    """按 UTF-8 读取文本。"""
    return path.read_text(encoding="utf-8")


def load_yaml(path: Path) -> dict[str, Any]:
    """按 UTF-8 载入 YAML。"""
    loaded = yaml.safe_load(read_text(path))
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} 顶层不是映射")
    return loaded


def section_of(path_text: str, keyword: str) -> str:
    """截取包含 keyword 的标题所在章节，直到下一同级或更高级标题。"""
    lines = path_text.splitlines()
    start: int | None = None
    level = 0
    for index, line in enumerate(lines):
        match = re.match(r"^(#{1,6})\s+(.*)$", line)
        if match and keyword in match.group(2):
            start = index + 1
            level = len(match.group(1))
            break
    if start is None:
        return ""
    body: list[str] = []
    for line in lines[start:]:
        match = re.match(r"^(#{1,6})\s+", line)
        if match and len(match.group(1)) <= level:
            break
        body.append(line)
    return "\n".join(body)


def check_basin_tokens(all_docs: str, cfg: dict[str, Any]) -> list[str]:
    """检查流域面积、时段长、站点、泰森权重与业务阈值出现在文档中。"""
    basin = cfg["basin"]
    business = cfg["business"]
    tokens = [
        f"{float(basin['area_km2']):.0f}",
        f"{float(basin['dt_h']):.0f}",
        *[str(name) for name in basin["stations"]],
        *[str(weight) for weight in basin["thiessen_weights"].values()],
        f"{float(business['warning_flow']):.0f}",
        f"{float(business['guarantee_flow']):.0f}",
    ]
    return [f"配置值 {token!r} 未出现在任何交付文档中" for token in tokens
            if token not in all_docs]


def check_metrics(report_text: str, metrics: dict[str, Any]) -> list[str]:
    """检查每场洪水的 DC 与 RMSE 以六位小数出现在报告中。"""
    errors: list[str] = []
    for event_id, values in metrics["events"].items():
        for key in ("dc", "rmse"):
            token = f"{float(values[key]):.6f}"
            if token not in report_text:
                errors.append(f"{event_id}.{key}={token} 未出现在 REPORT.md")
    return errors


def check_api_paths(
    srs_text: str, readme_text: str, report_text: str, spec: dict[str, Any]
) -> list[str]:
    """检查 openapi.yaml 的每个路径都进入 SRS 外部接口章节与 README/REPORT。"""
    external = section_of(srs_text, "外部接口")
    if not external:
        return ["docs/SRS.md 缺少「外部接口」章节"]
    errors: list[str] = []
    for path in spec.get("paths", {}):
        if path not in external:
            errors.append(f"路径 {path} 未出现在 SRS 外部接口章节")
        if path not in readme_text and path not in report_text:
            errors.append(f"路径 {path} 未出现在 README.md 或 REPORT.md")
    return errors


def check_figures(report_text: str) -> list[str]:
    """检查 REPORT.md 引用的每个 figures 文件真实存在。"""
    refs = sorted(set(re.findall(
        r"figures/[A-Za-z0-9_.-]+\.(?:png|svg|csv|json)", report_text
    )))
    return [f"图表文件不存在: {ref}" for ref in refs if not (ROOT / ref).is_file()]


def main() -> int:
    """执行全部交叉校验并打印逐项结果。"""
    readme_text = read_text(README)
    srs_text = read_text(SRS)
    report_text = read_text(REPORT)
    all_docs = readme_text + "\n" + srs_text + "\n" + report_text

    cfg = load_yaml(ROOT / "configs" / "basin.yaml")
    metrics = json.loads(read_text(ROOT / "figures" / "metrics.json"))
    spec = load_yaml(DOCS / "openapi.yaml")

    checks = [
        ("basin.yaml 关键值", check_basin_tokens(all_docs, cfg)),
        ("metrics.json 指标", check_metrics(report_text, metrics)),
        ("openapi.yaml 路径",
         check_api_paths(srs_text, readme_text, report_text, spec)),
        ("REPORT 图表引用", check_figures(report_text)),
    ]
    errors: list[str] = []
    for name, found in checks:
        if found:
            print(f"FAIL {name}: {len(found)} 处不一致")
            errors.extend(found)
        else:
            print(f"PASS {name}")
    for error in errors:
        print(f"  - {error}")
    print(f"文档交叉校验 {'FAIL' if errors else 'PASS'}：{len(errors)} 处不一致")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
