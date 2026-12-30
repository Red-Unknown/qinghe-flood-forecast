"""pytest 全局夹具：项目根目录、率定数据与隔离的临时 SQLite 仓储。"""
from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _open_test_repository(db_path: Path) -> Any:
    """打开临时库并解除 sqlite3 的线程亲和，便于 TestClient 跨线程复用。"""
    from src.repository.db import open_repository

    repo = open_repository(db_path)
    repo._conn.close()
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    repo._conn = conn
    return repo


class _ThreadLocalRepoProxy:
    """按线程惰性打开同一个临时库，避免 sqlite3 连接跨线程复用。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._local = threading.local()
        self._repos: list[Any] = []

    @property
    def _repo(self) -> Any:
        repo = getattr(self._local, "repo", None)
        if repo is None:
            repo = _open_test_repository(self.db_path)
            self._local.repo = repo
            self._repos.append(repo)
        return repo

    def __getattr__(self, name: str) -> Any:
        return getattr(self._repo, name)

    def close_all(self) -> None:
        """夹具收尾时关闭所有线程连接，便于 Windows 删除临时目录。"""
        for repo in self._repos:
            repo.close()
        self._repos.clear()


@pytest.fixture(scope="module")
def params() -> dict[str, float]:
    """返回 calib-v1 的 16 个率定参数。"""
    from src.core.config import load_params

    return load_params("params/qinghe/calib-v1.yaml")


@pytest.fixture(scope="module")
def state0() -> dict[str, float]:
    """返回 event1 的七个初始状态变量。"""
    from src.core.config import load_basin_config
    from src.service.replay_core import load_state0

    return load_state0("event1", load_basin_config())


@pytest.fixture
def isolated_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_ThreadLocalRepoProxy]:
    """把所有服务模块与 API 依赖切到临时库，绝不触碰真实 data/db/qinghe.db。"""
    from src.api import deps
    from src.api.app import app
    from src.service import (
        correction_service,
        ensemble_service,
        forecast,
        ingest_service,
        issuer,
        scheduler,
        scheme,
        snapshot,
    )

    db_path = tmp_path / "test.sqlite"
    proxy = _ThreadLocalRepoProxy(db_path)
    for module in (
        correction_service,
        ensemble_service,
        forecast,
        ingest_service,
        issuer,
        scheduler,
        scheme,
        snapshot,
    ):
        monkeypatch.setattr(module, "repo", proxy, raising=False)

    original_mech = snapshot.load_mechanics_config

    def _isolated_mech() -> dict[str, Any]:
        cfg = original_mech()
        cfg["runtime"]["snapshot_root"] = str(tmp_path / "snapshots")
        return cfg

    monkeypatch.setattr(snapshot, "load_mechanics_config", _isolated_mech)
    monkeypatch.setattr(ensemble_service, "load_mechanics_config", _isolated_mech)

    def _health_repo() -> Any:
        return _open_test_repository(db_path)

    monkeypatch.setattr("src.api.app.open_repository", _health_repo)

    def _get_repo() -> Iterator[Any]:
        repo = _open_test_repository(db_path)
        try:
            yield repo
        finally:
            repo.close()

    app.dependency_overrides[deps.get_repo] = _get_repo
    yield proxy
    app.dependency_overrides.pop(deps.get_repo, None)
    proxy.close_all()


@pytest.fixture
def api_client(isolated_repo: _ThreadLocalRepoProxy) -> Iterator[Any]:
    """返回绑定到临时库的 TestClient。"""
    from fastapi.testclient import TestClient

    from src.api.app import app

    client = TestClient(app)
    yield client
    client.close()
