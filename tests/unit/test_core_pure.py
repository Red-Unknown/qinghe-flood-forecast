"""核心纯函数不得修改传入的参数/状态；split_sources 保留四参数调用。"""
from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from src.core.evapotranspire import evapotranspire
from src.core.route import muskingum, route
from src.core.runoff import runoff
from src.core.split_sources import split_sources


def _call_evapotranspire(prm: dict[str, float], state: dict[str, float]) -> Any:
    return evapotranspire(10.0, 2.0, state["WU"], state["WL"], state["WD"], prm)


def _call_runoff(prm: dict[str, float], state: dict[str, float]) -> Any:
    del state
    return runoff(10.0, 20.0, prm)


def _call_split_sources(prm: dict[str, float], state: dict[str, float]) -> Any:
    return split_sources(10.0, 1.0, state["S"], prm)


def _call_route(prm: dict[str, float], state: dict[str, float]) -> Any:
    del state
    return route(
        [1.0] * 5, [0.5] * 5, [0.2] * 5,
        QS0=0.0, QI0=0.0, QG0=0.0, prm=prm, u_conv=92.592592,
    )


def _call_muskingum(prm: dict[str, float], state: dict[str, float]) -> Any:
    del state, prm
    return muskingum([1.0] * 5, 10.0, 0.2)


_CALLS: tuple[Callable[[dict[str, float], dict[str, float]], Any], ...] = (
    _call_evapotranspire,
    _call_runoff,
    _call_split_sources,
    _call_route,
    _call_muskingum,
)


@pytest.mark.parametrize("call", _CALLS, ids=[
    "evapotranspire", "runoff", "split_sources", "route", "muskingum",
])
def test_pure_functions_do_not_mutate_inputs(call, params, state0):
    """（输入数据：蒸散发/产流/水源划分/汇流/河道演算函数的参数副本；
    预期结果：调用后 prm 与 state0 与调用前完全一致）"""
    before_prm = copy.deepcopy(params)
    before_state = copy.deepcopy(state0)
    call(params, state0)
    assert params == before_prm
    assert state0 == before_state


def test_split_sources_four_arg_call(params):
    """（输入数据：split_sources(R_perm, FR, S0, prm) 四参数调用；
    预期结果：返回长度 4 的有限数值元组 (RS, RI, RG, S1)）"""
    result = split_sources(5.0, 1.0, 10.0, params)
    assert len(result) == 4
    assert all(np.isfinite(value) for value in result)
