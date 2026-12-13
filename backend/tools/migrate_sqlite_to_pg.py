"""把旧 SQLite 库的数据搬到 PostgreSQL。

只在你需要带走历史数据时用；全新部署不需要（直接 ``alembic upgrade head`` 建空库）。

用法：

    # 1) 先在目标库建表
    python -m alembic upgrade head

    # 2) 搬数据
    python tools/migrate_sqlite_to_pg.py \
        --sqlite ./bot_saas.db \
        --pg "postgresql+asyncpg://ypt:密码@127.0.0.1:5432/ypt"

设计要点：
- 按 ``Base.metadata.sorted_tables`` 的外键依赖顺序写，不会插成孤儿行
- 保留原始 id（外键引用的都是 id），搬完把每张表的序列重置到 max(id)
- 表不存在就跳过；单表失败不会中断其他表（最后汇总报错）
- ``--dry-run`` 只统计不写
"""
from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.db.base import Base  # noqa: E402
import app.models  # noqa: E402,F401


def sqlite_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


async def migrate(sqlite_path: str, pg_url: str, batch: int, dry_run: bool) -> int:
    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    existing = sqlite_tables(src)

    engine = create_async_engine(pg_url)
    failures: list[str] = []
    total_rows = 0

    async with engine.begin() as conn:
        # 目标库必须是建好的空表结构
        for table in Base.metadata.sorted_tables:
            name = table.name
            if name not in existing:
                print(f"跳过 {name}（源库没有）")
                continue

            columns = [c.name for c in table.columns]
            cols_sql = ", ".join(f'"{c}"' for c in columns)
            placeholders = ", ".join(f":{c}" for c in columns)
            stmt = text(f'INSERT INTO "{name}" ({cols_sql}) VALUES ({placeholders})')

            rows = src.execute(f'SELECT {cols_sql} FROM "{name}"').fetchall()
            if not rows:
                continue

            if dry_run:
                print(f"[dry-run] {name}: {len(rows)} 行")
                total_rows += len(rows)
                continue

            payload = [dict(r) for r in rows]
            try:
                for i in range(0, len(payload), batch):
                    await conn.execute(stmt, payload[i : i + batch])
                total_rows += len(payload)
                print(f"{name}: {len(payload)} 行")
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{name}: {exc}")
                print(f"失败 {name}: {exc}")

        # 序列重置：SQLite 的 id 是自增整数，PG 要手动把 sequence 拨到 max(id)
        if not dry_run:
            for table in Base.metadata.sorted_tables:
                pk = list(table.primary_key.columns)
                if len(pk) != 1 or pk[0].name != "id":
                    continue
                if table.name not in existing:
                    continue
                try:
                    await conn.execute(
                        text(
                            f"SELECT setval("
                            f"pg_get_serial_sequence('\"{table.name}\"', 'id'), "
                            f"COALESCE((SELECT MAX(id) FROM \"{table.name}\"), 1), true)"
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"序列重置跳过 {table.name}: {exc}")

    await engine.dispose()
    src.close()

    print(f"\n共搬 {total_rows} 行")
    if failures:
        print("以下表失败（建议单独排查后再搬）：")
        for f in failures:
            print("  -", f)
        return 2
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLite → PostgreSQL 数据搬迁")
    parser.add_argument("--sqlite", required=True, help="旧 SQLite 文件路径")
    parser.add_argument("--pg", required=True, help="目标库 URL，如 postgresql+asyncpg://...")
    parser.add_argument("--batch", type=int, default=500, help="每批插入行数")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写入")
    args = parser.parse_args()

    if not Path(args.sqlite).exists():
        print(f"找不到 SQLite 文件：{args.sqlite}")
        return 1

    return asyncio.run(migrate(args.sqlite, args.pg, args.batch, args.dry_run))


if __name__ == "__main__":
    sys.exit(main())
