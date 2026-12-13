"""轻量迁移。

开发期反复改模型，Alembic 太重；这里只做一件事：
**发现模型里有、库里没有的列，就 ALTER TABLE ADD COLUMN 补上。**

只加不删不改类型 —— 真正的破坏性变更仍然要写 alembic 脚本人工确认。
只支持 PostgreSQL。
"""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.db.base import Base

logger = logging.getLogger(__name__)


async def _existing_columns(conn: AsyncConnection, table: str) -> set[str]:
    rows = (
        await conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = :t"
            ),
            {"t": table},
        )
    ).all()
    return {row[0] for row in rows}


def _column_ddl(column) -> str:
    """把 SQLAlchemy 列定义翻译成 ADD COLUMN 能用的片段。"""
    try:
        type_sql = column.type.compile(dialect=_ACTIVE_DIALECT)
    except Exception:  # noqa: BLE001
        type_sql = "TEXT"

    parts = [f'"{column.name}"', type_sql]

    default = getattr(column, "default", None)
    if default is not None and getattr(default, "is_scalar", False):
        value = default.arg
        if isinstance(value, bool):
            # PostgreSQL 的 boolean 不接受 DEFAULT 1/0，必须是 TRUE/FALSE
            parts.append(f"DEFAULT {'TRUE' if value else 'FALSE'}")
        elif isinstance(value, (int, float)):
            parts.append(f"DEFAULT {value}")
        elif isinstance(value, str):
            escaped = value.replace("'", "''")
            parts.append(f"DEFAULT '{escaped}'")

    return " ".join(parts)


_ACTIVE_DIALECT = None


async def run_migrations(engine: AsyncEngine) -> list[str]:
    """返回本次实际执行的 ALTER 语句列表，便于日志留痕。"""
    global _ACTIVE_DIALECT
    _ACTIVE_DIALECT = engine.dialect

    applied: list[str] = []

    async with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            try:
                existing = await _existing_columns(conn, table.name)
            except Exception:  # noqa: BLE001 - 表还不存在，create_all 会建
                continue
            if not existing:
                continue

            for column in table.columns:
                if column.name in existing:
                    continue
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN {_column_ddl(column)}'
                try:
                    await conn.execute(text(ddl))
                    applied.append(ddl)
                    logger.info("迁移：%s", ddl)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("迁移失败（%s）：%s", table.name, exc)

    return applied
