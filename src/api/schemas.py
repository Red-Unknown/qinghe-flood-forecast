"""API 请求/响应模型（Pydantic v2）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class IngestRequest(BaseModel):
    """事件数据摄取请求；支持 csv_path 或 inline csv_content 二选一。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_id: str = Field(
        ..., min_length=1, description="场次编号", examples=["event1"]
    )
    csv_path: str | None = Field(
        default=None,
        description="CSV 文件路径（绝对路径或相对项目根目录）",
        examples=["tests/data/event1_正常.csv"],
    )
    csv_content: str | None = Field(
        default=None,
        description="可选：直接上传的 CSV 文本（便于 Web 工作台演示质控拦截）",
    )
    strict: bool = Field(
        default=True,
        description="严格模式：除短时缺测插补外，任何质控问题都拒绝入表（默认开启）",
        examples=[True],
    )


class ForecastCreateRequest(BaseModel):
    """创建预报请求；mode=async 时以 202 返回排队标识。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_id: str = Field(..., min_length=1, description="场次编号", examples=["event1"])
    scheme_id: str | None = Field(
        default=None, description="方案编号；为空时使用当前激活方案", examples=["calib-v1"]
    )
    mode: Literal["sync", "async"] = Field(
        default="sync", description="执行模式：sync 同步返回，async 后台执行"
    )
    operator: str = Field(
        default="system", min_length=1, description="操作人", examples=["预报员甲"]
    )


class ForecastSummary(BaseModel):
    """预报摘要（列表接口条目）；附加字段原样透传。"""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    forecast_id: str = Field(..., description="预报编号", examples=["fc-20261124-001"])
    event_id: str = Field(..., description="场次编号", examples=["event1"])
    scheme_id: str | None = Field(default=None, description="方案编号")
    status: str = Field(default="queued", description="预报状态")
    created_at: str | None = Field(default=None, description="创建时间（ISO 8601）")
    finished_at: str | None = Field(default=None, description="完成时间（ISO 8601）")
    dc: float | None = Field(default=None, description="确定性系数")
    rmse: float | None = Field(default=None, description="均方根误差")
    peak_error: float | None = Field(default=None, description="洪峰误差")
    time_error: float | None = Field(default=None, description="峰现时间误差")
    warnings: list[dict[str, Any]] = Field(default_factory=list, description="预警列表")
    snapshot_id: str | None = Field(default=None, description="快照编号")
    error: str | None = Field(default=None, description="失败原因")


class SchemeCreateRequest(BaseModel):
    """新增/更新预报方案请求。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scheme_id: str = Field(..., min_length=1, examples=["calib-v1"])
    model_version: str = Field(..., min_length=1, examples=["xaj-v2"])
    param_version: str = Field(..., min_length=1, examples=["calib-2026v1"])
    basin_config: str = Field(..., min_length=1, examples=["configs/basin.yaml"])
    activate: bool = Field(default=False, description="是否立即激活该方案")


class IssueRequest(BaseModel):
    """预报签发请求；角色来自请求体。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role: str = Field(..., min_length=1, description="操作角色", examples=["validator"])
    operator: str = Field(..., min_length=1, description="操作人", examples=["值班员乙"])
    note: str = Field(default="", description="签发备注")


class HydrographPoint(BaseModel):
    """洪水过程线单个采样点，未列出的字段原样透传。"""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    step: int | None = Field(default=None, description="时段序号")
    timestamp: str | None = Field(default=None, description="时刻（ISO 8601）")
    q_obs: float | None = Field(default=None, description="实测流量 m³/s")
    q_sim: float | None = Field(default=None, description="预报流量 m³/s")
    areal_p: float | None = Field(default=None, description="面雨量 mm")


class CorrectionRequest(BaseModel):
    """实时滚动校正请求（O1）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_id: str = Field(..., min_length=1, description="场次编号", examples=["event2"])
    scheme_id: str | None = Field(
        default=None, description="方案编号；为空时使用当前激活方案"
    )
    gain: float | None = Field(
        default=None, ge=0.0, le=1.0, description="状态反馈增益（0~1）"
    )
    lead_steps: int = Field(
        default=1, ge=1, le=8, description="预见步数（每步 6 小时）"
    )
    state_bias_scale: float = Field(
        default=1.0, gt=0.0, le=2.0, description="初始蓄水状态偏差系数（演示干湿偏差）"
    )
    operator: str = Field(default="system", min_length=1, description="操作人")


class AlertNotifyRequest(BaseModel):
    """预警通知手动推送/测试请求（O2）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    webhook_url: str | None = Field(
        default=None, description="可选：临时指定 Webhook 地址覆盖环境变量"
    )


class EnsembleCreateRequest(BaseModel):
    """集合预报运行请求（O3）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scheme_id: str | None = Field(
        default=None, description="方案编号；为空时使用当前激活方案"
    )
    max_workers: int | None = Field(
        default=None, ge=1, le=16, description="并行计算线程数"
    )
    operator: str = Field(default="system", min_length=1, description="操作人")
