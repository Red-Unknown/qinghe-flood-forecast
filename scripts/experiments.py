"""率定后实验：过程线、精度表、参数敏感性与异参同效对比。

数据隔离：率定场次路径一律经 event_path() 从 calibration 白名单解析；
检验场次只经 src.cli.evaluate 的 evaluate_event / simulate_event 函数访问，
本脚本不直接读取其文件，也不得据其结果回调参数。
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
import yaml

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cli.evaluate import evaluate_event, event_metrics, simulate_event  # noqa: E402
from src.core.config import PROJECT_ROOT, event_path, load_basin_config, load_params  # noqa: E402
from src.core.metrics import dc_coefficient  # noqa: E402
from src.core.simulate import simulate  # noqa: E402

FIG = PROJECT_ROOT / "figures"
MAIN_PARAMS = "params/qinghe/calib-v1.yaml"
ALT_PARAMS = "params/qinghe/calib-v1-alt.yaml"
SENSITIVITY_KEYS = ("K", "WUM", "SM", "KI", "KG", "CI", "CG")
DISTINCT_KEYS = ("KI", "KG", "CS", "CI", "CG")

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def load_calibration_events(cfg: dict) -> list[dict]:
    """只按 calibration 白名单读取场次数据。"""
    ds = cfg["data_source"]
    index = pd.read_csv(PROJECT_ROOT / ds["root"] / ds["events_index"], encoding=ds["encoding"])
    events: list[dict] = []
    for event_id in ds["calibration"]:
        frame = pd.read_csv(event_path(event_id, cfg), encoding=ds["encoding"])
        row = index.loc[index["场次编号"] == event_id].iloc[0]
        state0 = {
            "WU": float(row["初始WU(mm)"]),
            "WL": float(row["初始WL(mm)"]),
            "WD": float(row["初始WD(mm)"]),
            "S": float(row["初始S(mm)"]),
            "QS": float(row["初始QS(m³/s)"]),
            "QI": float(row["初始QI(m³/s)"]),
            "QG": float(row["初始QG(m³/s)"]),
        }
        events.append(
            {
                "id": event_id,
                "p": frame["面雨量P(mm)"].to_numpy(float),
                "em": frame["蒸发皿EM(mm)"].to_numpy(float),
                "q": frame["实测流量Q(m3/s)"].to_numpy(float),
                "state0": state0,
            }
        )
    return events


def local_run(
    prm: dict[str, float], events: list[dict], u_conv: float, dt_h: float
) -> tuple[np.ndarray, np.ndarray]:
    """在率定场次上返回各场 DC 与模拟洪峰。"""
    dcs: list[float] = []
    peaks: list[float] = []
    for event in events:
        q_sim = simulate(
            event["p"], event["em"], prm, event["state0"], u_conv=u_conv, dt_h=dt_h
        ).Q
        dcs.append(float(dc_coefficient(event["q"], q_sim)))
        peaks.append(float(np.max(q_sim)))
    return np.asarray(dcs), np.asarray(peaks)


def hydrographs(cfg: dict, prm: dict[str, float]) -> None:
    """绘制四场洪水过程线（雨量柱 + 实测/模拟流量）。"""
    u_conv = float(cfg["basin"]["u_conv"])
    dt_h = float(cfg["basin"]["dt_h"])
    panels: list[tuple[str, dict, np.ndarray]] = []
    for event in load_calibration_events(cfg):
        q_sim = simulate(
            event["p"], event["em"], prm, event["state0"], u_conv=u_conv, dt_h=dt_h
        ).Q
        panels.append((event["id"], event, np.asarray(q_sim)))
    for event_id in cfg["data_source"]["validation"]:
        panel = simulate_event(event_id, prm, cfg)
        panels.append((event_id, panel, panel["q_sim"]))

    fig, axes = plt.subplots(2, 2, figsize=(14, 9))
    for ax, (event_id, panel, q_sim) in zip(axes.flat, panels, strict=False):
        steps = np.arange(len(panel["p"]))
        ax.plot(steps, panel["q"], color="#1f77b4", lw=1.8, label="实测流量")
        ax.plot(steps, q_sim, color="#d62728", lw=1.6, ls="--", label="模拟流量")
        ax_right = ax.twinx()
        ax_right.bar(steps, panel["p"], width=0.4, color="#6baed6", alpha=0.55, label="面雨量")
        rain_top = max(float(np.max(panel["p"])) * 3.0, 1.0)
        ax_right.set_ylim(0.0, rain_top)
        handles1, labels1 = ax.get_legend_handles_labels()
        handles2, labels2 = ax_right.get_legend_handles_labels()
        ax.legend(handles1 + handles2, labels1 + labels2, loc="upper right", fontsize=8)
        ax.set_title(event_id)
        ax.set_xlabel("时段序号（Δt = 6 h）")
        ax.set_ylabel("流量 (m³/s)")
        ax_right.set_ylabel("面雨量 (mm)")
        ax.grid(alpha=0.2)
    fig.suptitle("青河流域率定与检验场次洪水过程线", fontsize=15)
    fig.tight_layout()
    fig.savefig(FIG / "hydrographs.png", dpi=160)
    fig.savefig(FIG / "hydrographs.svg")
    plt.close(fig)
    print("已写出 hydrographs.png / hydrographs.svg")


def metrics_table(cfg: dict, prm: dict[str, float]) -> list[dict]:
    """生成四场次精度表。"""
    u_conv = float(cfg["basin"]["u_conv"])
    dt_h = float(cfg["basin"]["dt_h"])
    rows: list[dict] = []
    for event in load_calibration_events(cfg):
        q_sim = simulate(
            event["p"], event["em"], prm, event["state0"], u_conv=u_conv, dt_h=dt_h
        ).Q
        rows.append({"event": event["id"], **event_metrics(event["q"], np.asarray(q_sim))})
    for event_id in cfg["data_source"]["validation"]:
        rows.append({"event": event_id, **evaluate_event(event_id, prm, cfg)})
    columns = ["event", "dc", "rmse", "peak_error_pct", "peak_time_error_steps"]
    with (FIG / "metrics_table.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    print("已写出 metrics_table.csv")
    return rows


def sensitivity(cfg: dict, prm: dict[str, float], events: list[dict]) -> None:
    """逐参数 ±10% 扰动，样本内比较 DC 与洪峰变化。"""
    u_conv = float(cfg["basin"]["u_conv"])
    dt_h = float(cfg["basin"]["dt_h"])
    spec = yaml.safe_load((PROJECT_ROOT / MAIN_PARAMS).read_text(encoding="utf-8"))
    ranges = spec["ranges"]
    baseline_dcs, baseline_peaks = local_run(prm, events, u_conv, dt_h)
    base_dc = float(baseline_dcs.mean())
    base_peak = float(baseline_peaks.mean())
    rows: list[dict] = []
    for key in SENSITIVITY_KEYS:
        for factor in (-0.1, 0.1):
            trial = dict(prm)
            lo, hi = ranges[key]
            trial[key] = float(np.clip(prm[key] * (1.0 + factor), lo, hi))
            dcs, peaks = local_run(trial, events, u_conv, dt_h)
            rows.append(
                {
                    "param": key,
                    "perturbation": f"{factor:+.0%}",
                    "dc_mean": round(float(dcs.mean()), 6),
                    "peak_mean": round(float(peaks.mean()), 6),
                    "dc_delta": round(float(dcs.mean()) - base_dc, 6),
                    "peak_delta": round(float(peaks.mean()) - base_peak, 6),
                }
            )
    columns = ["param", "perturbation", "dc_mean", "peak_mean", "dc_delta", "peak_delta"]
    with (FIG / "sensitivity.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    labels = [f"{row['param']} {row['perturbation']}" for row in rows]
    xpos = np.arange(len(labels))
    fig, axes = plt.subplots(2, 1, figsize=(14, 8), sharex=True)
    dc_deltas = [row["dc_delta"] for row in rows]
    peak_deltas = [row["peak_delta"] for row in rows]
    axes[0].bar(xpos, dc_deltas, color=["#2ca02c" if v >= 0 else "#d62728" for v in dc_deltas])
    axes[0].axhline(0.0, color="black", lw=0.8)
    axes[0].set_ylabel("平均 DC 变化")
    axes[0].set_title("参数敏感性（event1-3 样本内，逐参数 ±10%）")
    axes[1].bar(xpos, peak_deltas, color=["#2ca02c" if v >= 0 else "#d62728" for v in peak_deltas])
    axes[1].axhline(0.0, color="black", lw=0.8)
    axes[1].set_ylabel("平均模拟洪峰变化 (m³/s)")
    axes[1].set_xticks(xpos)
    axes[1].set_xticklabels(labels, rotation=60, ha="right", fontsize=8)
    fig.tight_layout()
    fig.savefig(FIG / "sensitivity.png", dpi=160)
    plt.close(fig)
    print("已写出 sensitivity.csv / sensitivity.png")


def equifinality(cfg: dict, events: list[dict], u_conv: float, dt_h: float) -> None:
    """比较主参数集与异参同效参数集的样本内及盲评表现。"""
    validation_ids = list(cfg["data_source"]["validation"])
    rows: list[dict] = []
    for label, rel_path in (("calib-v1", MAIN_PARAMS), ("calib-v1-alt", ALT_PARAMS)):
        prm = load_params(rel_path)
        dcs, _ = local_run(prm, events, u_conv, dt_h)
        blind = evaluate_event(validation_ids[0], prm, cfg)
        rows.append(
            {
                "set": label,
                "dc_mean_insample": round(float(dcs.mean()), 6),
                "dc_blind": blind["dc"],
                "rmse_blind": blind["rmse"],
                "peak_error_pct_blind": blind["peak_error_pct"],
                "peak_time_error_steps_blind": blind["peak_time_error_steps"],
                **{key: prm[key] for key in DISTINCT_KEYS},
            }
        )
    columns = [
        "set", "dc_mean_insample", "dc_blind", "rmse_blind",
        "peak_error_pct_blind", "peak_time_error_steps_blind", *DISTINCT_KEYS,
    ]
    with (FIG / "equifinality.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    labels = [row["set"] for row in rows]
    xpos = np.arange(len(labels))
    width = 0.35
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.bar(xpos - width / 2, [row["dc_mean_insample"] for row in rows], width,
           label="样本内平均 DC")
    ax.bar(xpos + width / 2, [row["dc_blind"] for row in rows], width,
           label="检验场次 DC")
    ax.set_ylim(min(min(row["dc_mean_insample"], row["dc_blind"]) for row in rows) - 0.01,
                1.002)
    ax.set_ylabel("确定性系数 DC")
    ax.set_xticks(xpos)
    ax.set_xticklabels(labels)
    ax.set_title("异参同效：两套参数的样本内与检验表现")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG / "equifinality.png", dpi=160)
    plt.close(fig)
    for row in rows:
        print(
            f"  {row['set']}: 样本内 DC={row['dc_mean_insample']:.6f}  "
            f"检验 DC={row['dc_blind']:.6f}"
        )
    print("已写出 equifinality.csv / equifinality.png")


def main() -> None:
    FIG.mkdir(parents=True, exist_ok=True)
    cfg = load_basin_config()
    prm = load_params(MAIN_PARAMS)
    events = load_calibration_events(cfg)
    u_conv = float(cfg["basin"]["u_conv"])
    dt_h = float(cfg["basin"]["dt_h"])

    hydrographs(cfg, prm)
    metrics_table(cfg, prm)
    sensitivity(cfg, prm, events)
    equifinality(cfg, events, u_conv, dt_h)
    print("全部实验产物已写入 figures/")


if __name__ == "__main__":
    main()
