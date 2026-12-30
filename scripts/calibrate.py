"""场次 1-3 参数率定：差分进化 + 局部精化，输出主参数集与异参同效参数集。

数据隔离约定：本脚本只从 configs/basin.yaml 的 calibration 白名单取事件，
路径一律经 src.core.config.event_path() 解析；不接触检验场次。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from scipy.optimize import differential_evolution, minimize

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.config import PROJECT_ROOT, event_path, load_basin_config  # noqa: E402
from src.core.metrics import dc_coefficient  # noqa: E402
from src.core.simulate import simulate  # noqa: E402
from src.core.types import PARAM_NAMES  # noqa: E402

INITIAL = PROJECT_ROOT / "params" / "qinghe" / "initial.yaml"
OUT_MAIN = PROJECT_ROOT / "params" / "qinghe" / "calib-v1.yaml"
OUT_ALT = PROJECT_ROOT / "params" / "qinghe" / "calib-v1-alt.yaml"

SPLIT_KEYS = ("KI", "KG", "CS", "CI", "CG")


def load_calibration_events(cfg: dict) -> list[dict]:
    """仅按 calibration 白名单加载场次；路径由 event_path 统一解析。"""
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


def dcs_for(
    prm: dict[str, float], events: list[dict], u_conv: float, dt_h: float
) -> np.ndarray:
    """返回各率定场次的 DC。"""
    return np.array(
        [
            dc_coefficient(
                ev["q"],
                simulate(
                    ev["p"], ev["em"], prm, ev["state0"], u_conv=u_conv, dt_h=dt_h
                ).Q,
            )
            for ev in events
        ],
        dtype=float,
    )


def objective(x: np.ndarray, events: list[dict], u_conv: float, dt_h: float) -> float:
    """最大化平均 DC，并对最差场次塌陷施加惩罚。"""
    prm = dict(zip(PARAM_NAMES, (float(v) for v in x), strict=False))
    dcs = dcs_for(prm, events, u_conv, dt_h)
    return 1.0 - float(dcs.mean()) + 0.001 * max(0.0, -float(dcs.min())) * 10.0


def local_refine(x0: np.ndarray, bounds: list[tuple[float, float]],
                 events: list[dict], u_conv: float, dt_h: float) -> np.ndarray:
    """从 DE 最优点出发做 L-BFGS-B 与 Nelder-Mead 精化，保留更优解。"""
    best = np.clip(np.asarray(x0, float), [b[0] for b in bounds], [b[1] for b in bounds])
    best_f = objective(best, events, u_conv, dt_h)
    methods = (
        ("L-BFGS-B", {"maxiter": 250, "ftol": 1e-10, "gtol": 1e-7, "maxls": 40}),
        ("Nelder-Mead", {"maxiter": 600, "xatol": 1e-7, "fatol": 1e-9}),
    )
    for method, options in methods:
        try:
            res = minimize(
                objective,
                best,
                args=(events, u_conv, dt_h),
                method=method,
                bounds=bounds,
                options=options,
            )
        except Exception:  # noqa: BLE001 - 局部精化失败时保留 DE 原解
            continue
        if not np.all(np.isfinite(res.x)):
            continue
        candidate = np.clip(res.x, [b[0] for b in bounds], [b[1] for b in bounds])
        value = objective(candidate, events, u_conv, dt_h)
        if value < best_f:
            best, best_f = candidate, value
    return best


def run_de(bounds: list[tuple[float, float]], events: list[dict],
           u_conv: float, dt_h: float, seed: int) -> np.ndarray:
    """按任务书指定的超参数运行差分进化。"""
    res = differential_evolution(
        objective,
        bounds,
        args=(events, u_conv, dt_h),
        strategy="best1bin",
        popsize=15,
        maxiter=80,
        tol=0.001,
        mutation=(0.4, 1.0),
        recombination=0.85,
        seed=seed,
        polish=True,
        workers=1,
        updating="immediate",
    )
    return np.asarray(res.x, float)


def physically_distinct(a: dict[str, float], b: dict[str, float],
                        ranges: dict[str, list[float]]) -> bool:
    """在 KI/KG 分配或 CS/CI/CG 消退上有明显差别即视为异参。"""
    for key in SPLIT_KEYS:
        lo, hi = ranges[key]
        if abs(a[key] - b[key]) > 0.08 * (hi - lo):
            return True
    return False


def build_alt_by_perturbation(best_prm: dict[str, float], ranges: dict[str, list[float]],
                              events: list[dict], u_conv: float, dt_h: float,
                              target_mean: float) -> dict[str, float] | None:
    """固定 KI/KG 为不同分配，重优化其余参数以保持样本内精度接近。"""
    base = np.array([best_prm[k] for k in PARAM_NAMES], float)
    idx = {name: i for i, name in enumerate(PARAM_NAMES)}
    free_idx = [i for i, name in enumerate(PARAM_NAMES) if name not in ("KI", "KG")]
    free_bounds = [
        (float(ranges[PARAM_NAMES[i]][0]), float(ranges[PARAM_NAMES[i]][1]))
        for i in free_idx
    ]
    for ki_scale, kg_scale in ((2.0, 0.5), (1.5, 0.7), (1.25, 0.85)):
        trial = base.copy()
        trial[idx["KI"]] = float(
            np.clip(best_prm["KG"] * ki_scale + 0.05, *ranges["KI"])
        )
        trial[idx["KG"]] = float(np.clip(best_prm["KI"] * kg_scale, *ranges["KG"]))

        def free_objective(y: np.ndarray, fixed: np.ndarray = trial) -> float:
            x = fixed.copy()
            x[free_idx] = y
            return objective(x, events, u_conv, dt_h)

        res = differential_evolution(
            free_objective,
            free_bounds,
            strategy="best1bin",
            popsize=12,
            maxiter=60,
            tol=0.002,
            mutation=(0.4, 1.0),
            recombination=0.85,
            seed=7,
            polish=True,
            workers=1,
            updating="immediate",
        )
        y = local_refine(res.x, free_bounds, events, u_conv, dt_h)
        candidate = trial.copy()
        candidate[free_idx] = y
        prm = dict(zip(PARAM_NAMES, (float(v) for v in candidate), strict=False))
        mean_dc = float(dcs_for(prm, events, u_conv, dt_h).mean())
        if abs(mean_dc - target_mean) < 0.01 and physically_distinct(prm, best_prm, ranges):
            return prm
    return None


def to_param_dict(x: np.ndarray, ranges: dict[str, list[float]]) -> dict[str, float]:
    """把优化向量裁剪到范围内后四舍五入为 6 位小数。"""
    lo = np.array([ranges[k][0] for k in PARAM_NAMES], float)
    hi = np.array([ranges[k][1] for k in PARAM_NAMES], float)
    clipped = np.clip(np.asarray(x, float), lo, hi)
    return {k: round(float(v), 6) for k, v in zip(PARAM_NAMES, clipped, strict=False)}


def write_yaml(path: Path, prm: dict[str, float], ranges: dict[str, list[float]],
               dc: np.ndarray, events: list[dict], seed: int, version: str) -> None:
    data = {
        "version": version,
        "model_version": "xaj-v2-linear-reservoir",
        "source": "青河流域数据包-学生版/params_initial.csv; 率定事件见 calibration.events",
        "params": prm,
        "ranges": {k: [float(ranges[k][0]), float(ranges[k][1])] for k in PARAM_NAMES},
        "calibration": {
            "events": [ev["id"] for ev in events],
            "algorithm": "differential_evolution",
            "seed": int(seed),
            "dc": {ev["id"]: round(float(v), 6) for ev, v in zip(events, dc, strict=False)},
        },
    }
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )


def print_dc(title: str, dc: np.ndarray) -> None:
    print(title)
    for event, value in zip(("场次1", "场次2", "场次3"), dc, strict=False):
        print(f"  {event}: DC={value:.6f}")
    print(f"  平均 DC={dc.mean():.6f}  最小 DC={dc.min():.6f}")


def main() -> None:
    cfg = load_basin_config()
    events = load_calibration_events(cfg)
    u_conv = float(cfg["basin"]["u_conv"])
    dt_h = float(cfg["basin"]["dt_h"])
    spec = yaml.safe_load(INITIAL.read_text(encoding="utf-8"))
    ranges = spec["ranges"]
    bounds = [(float(ranges[k][0]), float(ranges[k][1])) for k in PARAM_NAMES]

    initial_prm = {k: float(v) for k, v in spec["params"].items()}
    print_dc("=== 率定前（初始参数，场次 1-3）===", dcs_for(initial_prm, events, u_conv, dt_h))

    candidates: list[dict] = []
    for seed in (42, 2024):
        x = local_refine(
            run_de(bounds, events, u_conv, dt_h, seed), bounds, events, u_conv, dt_h
        )
        prm = to_param_dict(x, ranges)
        dc = dcs_for(prm, events, u_conv, dt_h)
        candidates.append({"seed": seed, "x": x, "prm": prm, "dc": dc,
                           "f": objective(x, events, u_conv, dt_h)})
        print_dc(f"=== 差分进化 seed={seed} + 局部精化后 ===", dc)

    best = min(candidates, key=lambda c: c["f"])
    print_dc("=== 选定主参数集（场次 1-3）===", best["dc"])

    other = max(candidates, key=lambda c: c["f"])
    alt_prm = None
    if abs(float(other["dc"].mean() - best["dc"].mean())) < 0.01 and physically_distinct(
        other["prm"], best["prm"], ranges
    ):
        alt_prm = other["prm"]
        alt_dc = other["dc"]
        alt_seed = other["seed"]
    else:
        alt_prm = build_alt_by_perturbation(
            best["prm"], ranges, events, u_conv, dt_h, float(best["dc"].mean())
        )
        if alt_prm is not None:
            alt_dc = dcs_for(alt_prm, events, u_conv, dt_h)
            alt_seed = best["seed"]

    write_yaml(OUT_MAIN, best["prm"], ranges, best["dc"], events, best["seed"], "calib-v1")
    print(f"已写入 {OUT_MAIN.relative_to(PROJECT_ROOT)}")

    if alt_prm is not None:
        write_yaml(OUT_ALT, alt_prm, ranges, alt_dc, events, alt_seed, "calib-v1-alt")
        print_dc("=== 异参同效参数集（场次 1-3）===", alt_dc)
        print(f"已写入 {OUT_ALT.relative_to(PROJECT_ROOT)}")
    else:
        print("警告：未找到样本内 DC 相差 < 0.01 且物理路径不同的异参同效解")

    if float(best["dc"].mean()) < 0.88:
        print("警告：三场平均 DC < 0.88，已尝试第二个随机种子；建议调整目标函数或边界")


if __name__ == "__main__":
    main()
