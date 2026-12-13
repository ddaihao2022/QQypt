"""把线上/本地 PG 的索引整理成「写多读多」该有的样子。

可以直接跑，也可以接进部署脚本（幂等，重复跑没事）：

    python tools/db_optimize.py --dry-run   # 只打印计划与现状
    python tools/db_optimize.py             # 真正执行

做三件事：
1. 删掉**重复/低价值**索引（主键重复索引、低基数字段索引）；
2. 给时间序列表补 BRIN（清理与区间统计用，占空间极小）；
3. ANALYZE，让优化器立刻用上新的统计信息。

为什么不在这里做分区：``bot_events`` 的主键是 ``id``，分表要把主键改成
``(id, created_at)``，全仓库 30 处 ``session.get(BotEvent, id)`` 都得改。
单表到几千万行之前，BRIN + 保留策略 + 索引瘦身已经够用；到阈值再上分区，
步骤写在 docs/DB.md「什么时候该分区」。
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # 让 tools/ 下能 import app.*

from sqlalchemy import text  # noqa: E402

from app.db.base import engine  # noqa: E402

logger = logging.getLogger("db_optimize")

#: 明确要删的索引（都是「重复主键」或「低基数」这两类）
DROP_INDEXES = [
    # 主键本身就是索引，SQLAlchemy 的 index=True 又建了一条一模一样的
    "ix_bot_events_id",
    "ix_send_logs_id",
    "ix_openapi_logs_id",
    "ix_login_logs_id",
    # 低基数：48 种事件类型、几个固定接口、一个用户名
    "ix_bot_events_event_type",
    "ix_openapi_logs_endpoint",
    "ix_login_logs_username",
    # 被 (username, created_at) 完全覆盖的前缀索引
    "ix_login_logs_username_created_at",
]

#: 要确保存在的索引（表名, 索引名, 定义）
ENSURE_INDEXES = [
    (
        "bot_events",
        "ix_bot_events_created_brin",
        'CREATE INDEX IF NOT EXISTS ix_bot_events_created_brin ON bot_events USING brin (created_at)',
    ),
    (
        "send_logs",
        "ix_send_logs_created_brin",
        'CREATE INDEX IF NOT EXISTS ix_send_logs_created_brin ON send_logs USING brin (created_at)',
    ),
    (
        "openapi_logs",
        "ix_openapi_logs_user_created",
        "CREATE INDEX IF NOT EXISTS ix_openapi_logs_user_created "
        "ON openapi_logs (user_id, created_at)",
    ),
    (
        "openapi_logs",
        "ix_openapi_logs_created_brin",
        "CREATE INDEX IF NOT EXISTS ix_openapi_logs_created_brin "
        "ON openapi_logs USING brin (created_at)",
    ),
]

ANALYZE_TABLES = ["bot_events", "send_logs", "openapi_logs", "login_logs", "global_logs"]


async def _table_exists(conn, table: str) -> bool:
    return bool(
        await conn.scalar(
            text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{table}"}
        )
    )


async def _index_exists(conn, name: str) -> bool:
    return bool(
        await conn.scalar(
            text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{name}"}
        )
    )


async def report(conn) -> None:
    rows = (
        await conn.execute(
            text(
                """
                SELECT relname AS table,
                       pg_size_pretty(pg_total_relation_size(c.oid)) AS total,
                       pg_size_pretty(pg_relation_size(c.oid))       AS heap,
                       pg_size_pretty(pg_indexes_size(c.oid))        AS indexes
                  FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = 'public' AND c.relkind = 'r'
                   AND relname = ANY(:tables)
                 ORDER BY pg_total_relation_size(c.oid) DESC
                """
            ),
            {"tables": ANALYZE_TABLES},
        )
    ).all()
    print("表大小：")
    for row in rows:
        print(f"  {row.table:<16} 合计 {row.total:>8} · 数据 {row.heap:>8} · 索引 {row.indexes:>8}")

    idx = (
        await conn.execute(
            text(
                """
                SELECT tablename, indexname, indexdef
                  FROM pg_indexes
                 WHERE schemaname = 'public' AND tablename = ANY(:tables)
                 ORDER BY tablename, indexname
                """
            ),
            {"tables": ANALYZE_TABLES},
        )
    ).all()
    print("\n现有索引：")
    for row in idx:
        kind = "brin" if "USING brin" in row.indexdef else "btree"
        print(f"  {row.tablename:<16} {row.indexname:<32} {kind}")


async def optimize(dry_run: bool = False) -> None:
    async with engine.begin() as conn:
        await report(conn)
        print("\n计划：")

        for name in DROP_INDEXES:
            if not await _index_exists(conn, name):
                print(f"  - 跳过 {name}（不存在）")
                continue
            if dry_run:
                print(f"  - 将删除 {name}")
                continue
            await conn.execute(text(f'DROP INDEX IF EXISTS "{name}"'))
            print(f"  - 已删除 {name}")

        for table, name, ddl in ENSURE_INDEXES:
            if not await _table_exists(conn, table):
                print(f"  - 跳过 {name}（表 {table} 不存在）")
                continue
            if await _index_exists(conn, name):
                print(f"  - 已有 {name}")
                continue
            if dry_run:
                print(f"  - 将创建 {name}")
                continue
            await conn.execute(text(ddl))
            print(f"  - 已创建 {name}")

        for table in ANALYZE_TABLES:
            if not await _table_exists(conn, table):
                continue
            if dry_run:
                print(f"  - 将 ANALYZE {table}")
                continue
            await conn.execute(text(f'ANALYZE "{table}"'))
            print(f"  - 已 ANALYZE {table}")

    if dry_run:
        print("\n（dry-run：没有改动任何东西）")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="索引瘦身 + BRIN + ANALYZE")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
    asyncio.run(optimize(dry_run=args.dry_run))
