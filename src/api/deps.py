"""FastAPI 依赖：仓储连接与角色校验。"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from fastapi import Header, HTTPException

from src.repository.db import open_repository
from src.repository.repo import Repository


def get_repo() -> Iterator[Repository]:
    """每次请求打开一个仓储连接，请求结束后关闭。"""
    repo = open_repository()
    try:
        yield repo
    finally:
        repo.close()


def require_role(allowed: set[str]) -> Callable[[str], str]:
    """生成基于 ``X-Role`` 请求头的角色校验依赖。

    契约中签发接口的角色来自请求体，因此该依赖当前只作为可复用助手暴露，
    签发路由直接校验请求体中的 ``role``。
    """

    def _check_role(x_role: str = Header(default="viewer")) -> str:
        if x_role not in allowed:
            raise HTTPException(status_code=403, detail=f"角色 {x_role!r} 无权限执行该操作")
        return x_role

    return _check_role
