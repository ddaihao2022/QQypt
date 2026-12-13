"""原子 upsert（PostgreSQL ON CONFLICT）。

「先 SELECT 再看有没有、没有就 INSERT」在并发下必然撞唯一约束——
两个请求同时查不到，然后同时插。PG 是真并发，撞得比单写者更频繁。

这里用 ``INSERT ... ON CONFLICT DO UPDATE`` 一条语句完成「有就累加、没有就插入」，
顺带省掉一次 SELECT。整条 SQL 只在 PG 上跑，不需要方言分支。
"""
from __future__ import annotations

import logging

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event import MessageQuotaUsage

logger = logging.getLogger(__name__)


async def bump_daily_usage(
    session: AsyncSession,
    bot_id: int,
    day: str,
    *,
    received: bool = False,
    sent: bool = False,
) -> None:
    """把某个机器人某天的收发计数 +1。

    调用方负责 commit。并发安全（依赖 ``uq_quota_bot_day`` 唯一约束）。
    """
    r = 1 if received else 0
    s = 1 if sent else 0
    if not r and not s:
        return

    stmt = pg_insert(MessageQuotaUsage).values(
        bot_id=bot_id, day=day, received=r, sent=s
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["bot_id", "day"],
        set_={
            "received": MessageQuotaUsage.received + r,
            "sent": MessageQuotaUsage.sent + s,
        },
    )
    await session.execute(stmt)
