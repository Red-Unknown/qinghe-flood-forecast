"""仓储入口：按配置解析数据库路径，建库建表并返回 Repository。"""

from __future__ import annotations

from pathlib import Path

import yaml

from .repo import Repository

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def open_repository(db_path: str | Path | None = None) -> Repository:
    """打开（必要时创建）SQLite 数据库并初始化模式。

    ``db_path`` 为 None 时读取 ``configs/mechanics.yaml`` 的 ``runtime.db_path``；
    相对路径一律相对于项目根目录解析。
    """
    if db_path is None:
        cfg_path = PROJECT_ROOT / "configs" / "mechanics.yaml"
        with cfg_path.open(encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh)
        raw_path = cfg["runtime"]["db_path"]
    else:
        raw_path = db_path

    path = Path(raw_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)

    repo = Repository(path)
    repo.initialize()
    return repo
