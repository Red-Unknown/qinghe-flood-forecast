"""逐时段水量平衡断言与截断告警（纯函数，无外部 I/O）。

截断是合法行为，必须单独记账：残差里先扣除截断量，再用相对容差判定守恒，
避免正常的上下界截断造成误报。

除逐时段校验外，另提供整场洪水的事件级闭合校验
（:func:`check_event_closure`）：逐时段式与状态更新式同源，只能发现算式漂移；
事件级式汇总输入、输出与两端状态，能发现"状态没跨时段传递""汇流丢水"这类
口径错误。
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from .types import BalanceRecord, ClosureRecord, WaterBalanceWarning


def _require(condition: bool, message: str) -> None:
    """正常情况使用 assert；若解释器以 -O 运行（assert 被禁用）则抛 ValueError。"""
    if __debug__:
        assert condition, message
    elif not condition:
        raise ValueError(message)


def make_warning(
    step: int, variable: str, raw: float, clamped: float, reason: str
) -> WaterBalanceWarning:
    """构造一条状态截断告警，delta = clamped - raw。"""
    return WaterBalanceWarning(
        step=int(step),
        variable=str(variable),
        raw=float(raw),
        clamped=float(clamped),
        delta=float(clamped) - float(raw),
        reason=str(reason),
    )


def check_soil_balance(
    step: int,
    P: float,
    E: float,
    R_perm: float,
    W_over: float,
    W0: float,
    W1_raw: float,
    W1: float,
    trunc_w: float,
    tol: float,
    floor: float,
) -> BalanceRecord:
    """检查张力水（三层土壤）逐时段守恒。

    恒等式：(P - E - R_perm - W_over) - (W1 - W0) - trunc_w == 0。
    其中 ``R_perm`` 为 ``R - W_over``，串层溢出 ``W_over`` 直接产流、不过土壤库。
    """
    residual = (P - E - R_perm - W_over) - (W1 - W0) - trunc_w
    limit = tol * max(P, floor)
    message = (
        f"土壤水量不平衡 @step={step}: 残差={residual!r}, 允许={limit!r} "
        f"(P={P!r}, E={E!r}, R_perm={R_perm!r}, W_over={W_over!r}, "
        f"W0={W0!r}, W1_raw={W1_raw!r}, W1={W1!r}, trunc_w={trunc_w!r})"
    )
    _require(abs(residual) < limit, message)
    return BalanceRecord(
        step=int(step),
        p=float(P),
        e=float(E),
        r_perm=float(R_perm),
        w_over=float(W_over),
        w0=float(W0),
        w1_raw=float(W1_raw),
        w1=float(W1),
        trunc_w=float(trunc_w),
        residual=float(residual),
    )


def check_freewater_balance(
    step: int,
    R_perm: float,
    RS: float,
    RI: float,
    RG: float,
    S0: float,
    S_raw: float,
    S1: float,
    trunc_s: float,
    tol: float,
    floor: float,
) -> None:
    """检查自由水蓄水库逐时段守恒（RS 为溢出补回后的地表径流）。

    恒等式：R_perm - (RS + RI + RG) - (S1 - S0) - trunc_s == 0。
    ``trunc_s`` 只记下界截断（S_raw < 0）；上界溢出已补回 RS，不是截断。
    """
    residual = R_perm - (RS + RI + RG) - (S1 - S0) - trunc_s
    limit = tol * max(R_perm, floor)
    message = (
        f"自由水量不平衡 @step={step}: 残差={residual!r}, 允许={limit!r} "
        f"(R_perm={R_perm!r}, RS={RS!r}, RI={RI!r}, RG={RG!r}, "
        f"S0={S0!r}, S_raw={S_raw!r}, S1={S1!r}, trunc_s={trunc_s!r})"
    )
    _require(abs(residual) < limit, message)


def check_event_closure(
    P: Sequence[float],
    E: Sequence[float],
    R_generated: Sequence[float],
    W: Sequence[float],
    S: Sequence[float],
    *,
    W_start: float,
    S_start: float,
    trunc_soil: float,
    trunc_free: float,
    impervious: float,
    tol: float,
    floor: float,
) -> ClosureRecord:
    """检查整场洪水的水量闭合（与逐时段式互相独立）。

    恒等式：

    ``Σ(P−E) − Σ(RS+RI+RG) − ΔW − ΔS + IM·ΣPE⁺ − Σtrunc_w − Σtrunc_s == 0``

    ``R_generated`` 取**三水源实际出流** ``RS_mm+RI_mm+RG_mm``（其中已含不透水
    面积产流 ``RIM`` 与串层溢出），而不是土壤侧算出的总产流——这样整条链
    土壤库 → 自由水库 → 三水源 被串起来校验；若某环节漏水，两侧立刻不等。
    ``RIM = IM·PE⁺`` 直接汇入地表、不从张力水库扣除（模型约定），故以
    ``+IM·ΣPE⁺`` 单独加回，是式中唯一允许的口径项。

    注意：``E`` 取自模型自身返回值，因此本式校验的是"各处账目是否互相一致"，
    不校验蒸发公式本身是否物理正确。
    """
    p = np.asarray(P, float)
    e = np.asarray(E, float)
    r = np.asarray(R_generated, float)
    w = np.asarray(W, float)
    s = np.asarray(S, float)
    if not (len(p) == len(e) == len(r) == len(w) == len(s)):
        raise ValueError("事件级闭合校验要求各序列等长")

    pe = p - e
    inflow = float(pe.sum())
    runoff = float(r.sum())
    soil_change = float(w[-1]) - float(W_start)
    freewater_change = float(s[-1]) - float(S_start)
    rim_bypass = float(impervious) * float(np.maximum(pe, 0.0).sum())
    residual = (
        inflow
        - runoff
        - soil_change
        - freewater_change
        + rim_bypass
        - float(trunc_soil)
        - float(trunc_free)
    )

    limit = tol * max(float(p.sum()), floor)
    message = (
        f"整场水量不闭合: 残差={residual!r}, 允许={limit!r} "
        f"(入={inflow!r}, 三水源出流={runoff!r}, ΔW={soil_change!r}, "
        f"ΔS={freewater_change!r}, RIM={rim_bypass!r}, "
        f"trunc_w={trunc_soil!r}, trunc_s={trunc_free!r})"
    )
    _require(abs(residual) < limit, message)
    return ClosureRecord(
        inflow=inflow,
        runoff=runoff,
        soil_change=soil_change,
        freewater_change=freewater_change,
        rim_bypass=rim_bypass,
        trunc_soil=float(trunc_soil),
        trunc_free=float(trunc_free),
        residual=residual,
    )
