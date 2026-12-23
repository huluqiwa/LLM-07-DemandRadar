"""SQLAlchemy 声明式基类。

所有表都继承 `Base`；`Base.metadata` 是 Alembic 的 `target_metadata`，
`alembic check` 依据它比对"模型 vs 数据库"是否存在漂移。
"""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """全部 ORM 模型的公共基类。"""
