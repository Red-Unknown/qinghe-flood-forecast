"""事件数据质控：缺测、负值、时间秩序、泰森交叉核对与短时插补。"""
from __future__ import annotations

from collections import Counter
from typing import Any

import numpy as np
import pandas as pd

from ..core.config import load_mechanics_config
from .reader import REQUIRED_COLUMNS
from .thiessen import areal_rainfall

ISSUE_TYPES: tuple[str, ...] = (
    "missing", "negative", "unordered", "interval", "thiessen", "duplicate",
)
DATA_COLUMNS: tuple[str, ...] = REQUIRED_COLUMNS[1:]
STATION_COLUMNS: tuple[str, ...] = tuple(col for col in DATA_COLUMNS if col.startswith("P_"))


def _setting(cfg: Any, path: tuple[str, ...], default: Any) -> Any:
    node = cfg
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def _qc_settings(cfg: dict[str, Any] | None) -> dict[str, Any]:
    source = cfg if isinstance(cfg, dict) and "qc" in cfg else load_mechanics_config()
    marks = _setting(source, ("qc", "missing_marks"), [-999, -999.0])
    interp = _setting(source, ("qc", "interpolation"), {})
    return {
        "marks": tuple(marks) if isinstance(marks, (list, tuple)) else (-999, -999.0),
        "enabled": bool(interp.get("enabled", True)) if isinstance(interp, dict) else True,
        "max_steps": int(interp.get("max_consecutive_steps", 2)) if isinstance(interp, dict) else 2,
        "atol": float(_setting(source, ("mechanics", "thiessen_atol"), 0.2)),
    }


def validate_event(
    df: pd.DataFrame,
    *,
    cfg: dict[str, Any] | None = None,
    strict: bool = True,
) -> tuple[pd.DataFrame, list[dict[str, Any]], pd.DataFrame]:
    """校验一场洪水数据，返回 ``(clean_df, issues, raw_df)``。

    ``raw_df`` 是调用方传入的原始帧，不做任何修改；``clean_df`` 是其副本，
    剔除无法修复的行，并把成功插补的单元格补上数值、置 ``quality_flag=1``。
    严格模式下只有插补成功的缺测问题被豁免（从返回的 issues 中移除），
    其余任何问题都会抛 ValueError。
    """
    settings = _qc_settings(cfg)
    raw_df = df
    n = len(df)
    clean = df.copy(deep=True)
    issues: list[dict[str, Any]] = []
    missing_issue_by_cell: dict[tuple[int, str], dict[str, Any]] = {}

    def add(
        kind: str,
        pos: int | None,
        column: str | None,
        value: Any,
        message: str,
    ) -> dict[str, Any]:
        issue = {
            "type": kind,
            "row": None if pos is None else int(df.index[pos]),
            "column": column,
            "value": value,
            "message": message,
        }
        issues.append(issue)
        return issue

    numeric = {col: pd.to_numeric(df[col], errors="coerce") for col in DATA_COLUMNS}
    missing_mask: dict[str, np.ndarray] = {}
    for col in DATA_COLUMNS:
        series = numeric[col]
        mask = (series.isna() | series.isin(settings["marks"])).to_numpy(dtype=bool)
        missing_mask[col] = mask
        for pos in np.flatnonzero(mask):
            cell = (int(pos), col)
            value = df[col].iloc[int(pos)]
            missing_issue_by_cell[cell] = add(
                "missing", int(pos), col, value, f"{col} 缺测（空值或缺测标记），取值 {value!r}",
            )

    bad_rows: set[int] = set()
    for col in DATA_COLUMNS:
        series = numeric[col]
        not_missing = ~pd.Series(missing_mask[col], index=df.index)
        negative = (series.lt(0) & not_missing).to_numpy(dtype=bool)
        for pos in np.flatnonzero(negative):
            pos = int(pos)
            bad_rows.add(pos)
            value = df[col].iloc[pos]
            add("negative", pos, col, value, f"{col} 出现物理上不可能的负值 {value}")

    # 时间列：严格递增、固定 6 小时、无重复。
    times = pd.to_datetime(df["时间"], errors="coerce")
    time_values = times.tolist()
    seen: set[Any] = set()
    for pos, stamp in enumerate(time_values):
        if pd.isna(stamp):
            bad_rows.add(pos)
            add("unordered", pos, "时间", df["时间"].iloc[pos], "时间无法解析")
            continue
        if pos > 0 and not pd.isna(time_values[pos - 1]):
            gap_h = (stamp - time_values[pos - 1]).total_seconds() / 3600.0
            if gap_h <= 0:
                bad_rows.add(pos)
                add(
                    "unordered", pos, "时间", stamp,
                    f"时间未严格递增（与上一时段间隔 {gap_h:g} 小时）",
                )
            elif abs(gap_h - 6.0) > 1e-6:
                bad_rows.add(pos)
                add("interval", pos, "时间", stamp, f"时段间隔 {gap_h:g} 小时，应为 6 小时")
        if stamp in seen:
            bad_rows.add(pos)
            add("duplicate", pos, "时间", stamp, "时间重复")
        seen.add(stamp)

    # 泰森交叉核对：缺测/负值行跳过，避免把单元格问题重复报成面雨量问题。
    try:
        recomputed = areal_rainfall(df, cfg=cfg)
    except ValueError:
        recomputed = None
    if recomputed is not None:
        given = numeric["面雨量P(mm)"]
        atol = settings["atol"]
        for pos in range(n):
            if pos in bad_rows or missing_mask["面雨量P(mm)"][pos]:
                continue
            if any(missing_mask[col][pos] for col in STATION_COLUMNS):
                continue
            if pd.isna(given.iloc[pos]) or pd.isna(recomputed.iloc[pos]):
                continue
            observed = float(given.iloc[pos])
            calculated = float(recomputed.iloc[pos])
            if abs(calculated - observed) > atol:
                add(
                    "thiessen", pos, "面雨量P(mm)", observed,
                    f"泰森重算 {calculated:.3f} mm 与面雨量列 {observed:.3f} mm 偏差超过 {atol} mm",
                )

    # 短时缺测：按行序位置索引线性插补，仅处理两端都有有效值的短缺口。
    repaired_cells: set[tuple[int, str]] = set()
    if settings["enabled"]:
        for col in DATA_COLUMNS:
            mask = missing_mask[col]
            column_index = clean.columns.get_loc(col)
            pos = 0
            while pos < n:
                if not mask[pos]:
                    pos += 1
                    continue
                end = pos
                while end < n and mask[end]:
                    end += 1
                repaired = False
                if end - pos <= settings["max_steps"] and pos > 0 and end < n:
                    left = numeric[col].iloc[pos - 1]
                    right = numeric[col].iloc[end]
                    if pd.notna(left) and pd.notna(right):
                        for j in range(pos, end):
                            frac = (j - (pos - 1)) / (end - (pos - 1))
                            value = float(left) + (float(right) - float(left)) * frac
                            clean.iloc[j, column_index] = value
                            repaired_cells.add((j, col))
                        repaired = True
                if not repaired:
                    bad_rows.update(range(pos, end))
                pos = end
    else:
        for col in DATA_COLUMNS:
            bad_rows.update(int(pos) for pos in np.flatnonzero(missing_mask[col]))

    for cell, issue in missing_issue_by_cell.items():
        if cell in repaired_cells:
            issue["repaired"] = True

    active_issues = [issue for issue in issues if not issue.get("repaired")] if strict else issues
    if strict and active_issues:
        raise ValueError(
            f"数据校验未通过，共 {len(active_issues)} 处问题：\n"
            + "\n".join(issue["message"] for issue in active_issues)
        )

    clean["quality_flag"] = 0
    flag_index = clean.columns.get_loc("quality_flag")
    for pos, _col in repaired_cells:
        clean.iloc[pos, flag_index] = 1
    keep = [pos for pos in range(n) if pos not in bad_rows]
    return clean.iloc[keep], active_issues, raw_df


def quality_summary(
    clean_df: pd.DataFrame,
    issues: list[dict[str, Any]],
) -> dict[str, Any]:
    """汇总各类型问题条数与插补行数。"""
    counts = Counter(issue.get("type") for issue in issues)
    result: dict[str, Any] = {kind: int(counts.get(kind, 0)) for kind in ISSUE_TYPES}
    result["counts"] = dict(result)
    result["total_issues"] = len(issues)
    if "quality_flag" in clean_df.columns:
        result["interpolated_rows"] = int((clean_df["quality_flag"] == 1).sum())
    else:
        result["interpolated_rows"] = 0
    return result
