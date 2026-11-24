"""方案服务：列出、新增、激活方案，全部委托仓储层。"""
from __future__ import annotations

from typing import Any

from .replay_core import LazyRepository

repo = LazyRepository()


def list_schemes() -> list[dict[str, Any]]:
    """返回全部方案（含 created_at / active，由仓储写入）。"""
    return repo.list_schemes()


def add_scheme(
    scheme_id: str,
    model_version: str,
    param_version: str,
    basin_config: str,
    activate: bool = False,
) -> dict[str, Any]:
    """新增或覆盖方案；activate=True 时同时置为唯一激活方案。"""
    repo.save_scheme(
        scheme_id, model_version, param_version, basin_config, active=activate
    )
    if activate:
        repo.activate_scheme(scheme_id)
    for scheme in repo.list_schemes():
        if scheme["scheme_id"] == scheme_id:
            return dict(scheme)
    raise KeyError(f"方案保存后未找到: {scheme_id}")


def activate_scheme(scheme_id: str) -> dict[str, Any]:
    """激活指定方案；未知方案由仓储抛 ValueError。"""
    repo.activate_scheme(scheme_id)
    for scheme in repo.list_schemes():
        if scheme["scheme_id"] == scheme_id:
            return dict(scheme)
    raise KeyError(f"未知方案: {scheme_id}")


def get_active_scheme() -> dict[str, Any] | None:
    """返回当前激活方案，没有则 None。"""
    scheme = repo.get_active_scheme()
    return dict(scheme) if scheme is not None else None
