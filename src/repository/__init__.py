"""仓储层：SQLite 持久化，供服务层与 API 层共用。"""

from .db import open_repository
from .repo import Repository

__all__ = ["Repository", "open_repository"]
