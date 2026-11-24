"""数据摄取与质控：CSV 读取、质控拦截、泰森面雨量重算。"""
from __future__ import annotations

from .qc import quality_summary, validate_event
from .reader import REQUIRED_COLUMNS, read_event_csv
from .thiessen import areal_rainfall

__all__ = [
    "REQUIRED_COLUMNS",
    "areal_rainfall",
    "quality_summary",
    "read_event_csv",
    "validate_event",
]
