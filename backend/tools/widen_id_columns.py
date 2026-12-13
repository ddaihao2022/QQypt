"""把 QQ 的 id 类列从 varchar(120) 加宽到 varchar(256)（幂等，可反复执行）。

背景：QQ 的 `msg_id` / `event_id` / openid 都是 `ROBOT1.0_...` 长串，偶尔超过 120 字符。
一超就是 asyncpg 的 StringDataRightTruncationError → 回调 500 → QQ 重试后丢消息，
用户侧表现为「群里 @ 机器人不理我」。

模型已经改成 String(256)，但 PostgreSQL 里已有的表不会自己变 —— 这个脚本负责 ALTER。
varchar 加长是元数据变更，不重写表，秒级完成。

用法：
    cd backend
    python tools/widen_id_columns.py --dry-run
    python tools/widen_id_columns.py
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402

#: (表, 列, 目标长度)
TARGETS = [
    ("bot_events", "event_id", 256),
    ("bot_events", "msg_id", 256),
    ("bot_events", "group_openid", 256),
    ("bot_events", "user_openid", 256),
    ("bot_events", "channel_id", 256),
    ("bot_events", "author_name", 256),
    ("send_logs", "event_id", 256),
    ("send_logs", "target", 256),
    ("send_logs", "qq_msg_id", 256),
]


async def current_lengths(session) -> dict[tuple[str, str], tuple[str, int | None]]:
    rows = (
        await session.execute(
            text(
                """
                SELECT table_name, column_name, data_type, character_maximum_length
                  FROM information_schema.columns
                 WHERE table_schema = 'public'
                   AND table_name IN ('bot_events', 'send_logs')
                """
            )
        )
    ).all()
    out: dict[tuple[str, str], tuple[str, int | None]] = {}
    for table, column, dtype, length in rows:
        out[(table, column)] = (dtype, length)
    return out


async def main(dry_run: bool) -> int:
    async with AsyncSessionLocal() as session:
        before = await current_lengths(session)
        todo = []
        for table, column, target in TARGETS:
            info = before.get((table, column))
            if info is None:
                print(f"  ? {table}.{column} 不存在，跳过")
                continue
            dtype, length = info
            if dtype != "character varying":
                print(f"  = {table}.{column} 是 {dtype}，不用改")
                continue
            if length is not None and length >= target:
                print(f"  = {table}.{column} 已经是 varchar({length})")
                continue
            print(f"  → {table}.{column} varchar({length}) -> varchar({target})")
            todo.append((table, column, target))

        if not todo:
            print("\n没有需要改的列。")
            return 0
        if dry_run:
            print(f"\n--dry-run：将执行 {len(todo)} 条 ALTER")
            return 0

        for table, column, target in todo:
            await session.execute(
                text(f'ALTER TABLE "{table}" ALTER COLUMN "{column}" TYPE varchar({target})')
            )
        await session.commit()

        after = await current_lengths(session)
        print("\n执行结果：")
        for table, column, target in todo:
            dtype, length = after.get((table, column), ("?", None))
            flag = "ok" if length == target else "!!"
            print(f"  {flag} {table}.{column} = {dtype}({length})")
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="加宽 QQ id 类列")
    parser.add_argument("--dry-run", action="store_true", help="只看计划，不改库")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.dry_run)))
