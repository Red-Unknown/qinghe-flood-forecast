"""汇流质量守恒：线性水库恒定入流达稳态、库蓄守恒与马斯京根系数和为 1。"""
from __future__ import annotations

import numpy as np
import pytest

from src.core.route import muskingum, route

U_CONV = 2000.0 / (3.6 * 6.0)


def test_linear_reservoir_reaches_steady_state(params):
    """（输入数据：恒定 RS/RI/RG 输入各 500 步、初始出流为 0 与率定参数；
    预期结果：三类水库出流收敛到 u_conv 乘以对应输入）"""
    qs, qi, qg = route(
        np.full(500, 1.0), np.full(500, 0.5), np.full(500, 0.2),
        0.0, 0.0, 0.0, params, u_conv=U_CONV,
    )
    assert qs[-1] == pytest.approx(U_CONV * 1.0, rel=1e-6)
    assert qi[-1] == pytest.approx(U_CONV * 0.5, rel=1e-6)
    assert qg[-1] == pytest.approx(U_CONV * 0.2, rel=1e-6)


def test_linear_reservoir_mass_balance(params):
    """（输入数据：10 步非恒定径流序列与非零初始出流；
    预期结果：累计入库减出库与库蓄变化的守恒残差 <1e-9）"""
    rain = np.array([0.0, 1.0, 3.0, 5.0, 2.0, 0.0, 4.0, 1.0, 0.0, 0.0])
    inputs = (rain, rain * 0.5, rain * 0.2)
    initials = (1.0, 2.0, 3.0)
    decays = (params["CS"], params["CI"], params["CG"])
    outputs = route(*inputs, *initials, params, u_conv=U_CONV)
    for inflow, outflow, q0, decay in zip(inputs, outputs, initials, decays, strict=True):
        residual = (
            (1.0 - decay) * (U_CONV * inflow.sum() - outflow.sum())
            - decay * (outflow[-1] - q0)
        )
        assert abs(residual) < 1e-9


def test_muskingum_coefficients_and_constant_inflow():
    """（输入数据：KE=13.5、x=0.16、Δt=6h 的马斯京根系数与 100 步恒定入流；
    预期结果：C0+C1+C2==1 且出流收敛到入流）"""
    ke, x, dt = 13.5, 0.16, 6.0
    den = ke - ke * x + 0.5 * dt
    c0 = (0.5 * dt - ke * x) / den
    c1 = (0.5 * dt + ke * x) / den
    c2 = (ke - ke * x - 0.5 * dt) / den
    assert c0 + c1 + c2 == pytest.approx(1.0, abs=1e-12)

    outflow = muskingum(np.full(100, 10.0), ke, x)
    assert outflow[-1] == pytest.approx(10.0, rel=1e-6)
    assert outflow[0] == 10.0
