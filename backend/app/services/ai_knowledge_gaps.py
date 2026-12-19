"""知识盲区雷达：在知识库未命中或转人工时记录问题，供前端「知识盲区」页复盘。

记录口径（只记真正需要补资料的信号，避免噪声）：
- ``miss``：知识库已启用，大库混合检索零命中且没有退回全量 —— 说明资料覆盖不到这个问题；
- ``handoff_keyword`` / ``handoff_ai``：该机器人真正触发了人工接管的请求。

去重：同一机器人、同一问题在短窗口内只记一条，避免重复提问把页面刷爆。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_chat import AIKnowledgeGap

logger = logging.getLogger(__name__)

#: 同一机器人同一问题在该窗口内只记一条
DEDUPE_WINDOW_SECONDS = 600

VALID_SOURCES = ("miss", "handoff_keyword", "handoff_ai")
VALID_STATUSES = ("open", "resolved", "ignored")


def normalize_question(question: str) -> str:
    return " ".join((question or "").strip().split())


async def _recently_recorded(
    session: AsyncSession, bot_id: int, question: str, source_reason: str
) -> bool:
    row = (
        await session.execute(
            select(AIKnowledgeGap.id)
            .where(
                AIKnowledgeGap.bot_id == bot_id,
                AIKnowledgeGap.question == question,
                AIKnowledgeGap.source_reason == source_reason,
                AIKnowledgeGap.created_at >= datetime.utcnow()
                - timedelta(seconds=DEDUPE_WINDOW_SECONDS),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return row is not None


async def record(
    session: AsyncSession,
    *,
    user_id: int,
    bot_id: int,
    question: str,
    source_reason: str,
    kb_mode: str = "off",
) -> AIKnowledgeGap | None:
    """记录一条知识盲区（不 commit，跟着调用方事务走）。

    重复问题在短窗口内跳过，返回 ``None``；窗口过后同题再次出现会作为新记录。
    """
    if source_reason not in VALID_SOURCES:
        raise ValueError(f"未知的 source_reason：{source_reason}")

    question = normalize_question(question)
    if not question:
        return None

    if await _recently_recorded(session, bot_id, question, source_reason):
        return None

    row = AIKnowledgeGap(
        user_id=user_id,
        bot_id=bot_id,
        question=question[:2000],
        source_reason=source_reason,
        kb_mode=(kb_mode or "off")[:16],
        status="open",
    )
    session.add(row)
    return row


async def record_miss(
    session: AsyncSession,
    *,
    user_id: int,
    bot_id: int,
    question: str,
    kb_mode: str = "miss",
) -> AIKnowledgeGap | None:
    """知识库检索零命中：说明资料没覆盖到这个问题。"""
    return await record(
        session,
        user_id=user_id,
        bot_id=bot_id,
        question=question,
        source_reason="miss",
        kb_mode=kb_mode,
    )


async def record_handoff(
    session: AsyncSession,
    *,
    user_id: int,
    bot_id: int,
    question: str,
    source_reason: str,
    kb_mode: str = "off",
) -> AIKnowledgeGap | None:
    """转人工：显式关键词（handoff_keyword）或 AI 判断（handoff_ai）。"""
    return await record(
        session,
        user_id=user_id,
        bot_id=bot_id,
        question=question,
        source_reason=source_reason,
        kb_mode=kb_mode,
    )


def _since(days: int) -> datetime:
    return datetime.utcnow() - timedelta(days=max(1, min(int(days), 365)))


async def list_gaps(
    session: AsyncSession,
    *,
    user_id: int,
    bot_id: int | None = None,
    status: str | None = None,
    days: int = 30,
    skip: int = 0,
    limit: int = 50,
) -> tuple[int, list[AIKnowledgeGap]]:
    """分页列出某用户的知识盲区，返回 ``(总数, 列表)``。"""
    cond = [AIKnowledgeGap.user_id == user_id, AIKnowledgeGap.created_at >= _since(days)]
    if bot_id is not None:
        cond.append(AIKnowledgeGap.bot_id == bot_id)
    if status in VALID_STATUSES:
        cond.append(AIKnowledgeGap.status == status)

    total = (
        await session.execute(select(func.count(AIKnowledgeGap.id)).where(*cond))
    ).scalar() or 0
    rows = (
        await session.execute(
            select(AIKnowledgeGap)
            .where(*cond)
            .order_by(AIKnowledgeGap.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()
    return int(total), list(rows)


async def aggregate(
    session: AsyncSession,
    *,
    user_id: int,
    bot_id: int | None = None,
    days: int = 30,
) -> dict:
    """聚合统计：总数、状态分布、来源分布、按机器人分布。"""
    cond = [AIKnowledgeGap.user_id == user_id, AIKnowledgeGap.created_at >= _since(days)]
    if bot_id is not None:
        cond.append(AIKnowledgeGap.bot_id == bot_id)

    total = (
        await session.execute(select(func.count(AIKnowledgeGap.id)).where(*cond))
    ).scalar() or 0

    status_rows = (
        await session.execute(
            select(AIKnowledgeGap.status, func.count(AIKnowledgeGap.id))
            .where(*cond)
            .group_by(AIKnowledgeGap.status)
        )
    ).all()
    by_status = {str(s): int(c) for s, c in status_rows}

    source_rows = (
        await session.execute(
            select(AIKnowledgeGap.source_reason, func.count(AIKnowledgeGap.id))
            .where(*cond)
            .group_by(AIKnowledgeGap.source_reason)
        )
    ).all()
    by_source = {str(s): int(c) for s, c in source_rows}

    bot_rows = (
        await session.execute(
            select(
                AIKnowledgeGap.bot_id,
                func.count(AIKnowledgeGap.id),
                func.sum(
                    case((AIKnowledgeGap.status == "open", 1), else_=0)
                ),
            )
            .where(*cond)
            .group_by(AIKnowledgeGap.bot_id)
            .order_by(AIKnowledgeGap.bot_id.asc())
        )
    ).all()
    by_bot = [
        {"bot_id": int(bid), "total": int(count), "open": int(opened or 0)}
        for bid, count, opened in bot_rows
    ]

    open_count = by_status.get("open", 0)
    return {
        "total": int(total),
        "open": open_count,
        "resolved": by_status.get("resolved", 0),
        "ignored": by_status.get("ignored", 0),
        "by_status": by_status,
        "by_source": by_source,
        "by_bot": by_bot,
        "days": int(days),
    }


async def update_status(
    session: AsyncSession,
    *,
    gap_id: int,
    user_id: int,
    status: str,
    note: str | None = None,
) -> AIKnowledgeGap | None:
    """更新盲区状态（只允许本人操作，返回更新后的行或 None）。"""
    if status not in VALID_STATUSES:
        raise ValueError(f"未知的 status：{status}")

    row = (
        await session.execute(
            select(AIKnowledgeGap).where(
                AIKnowledgeGap.id == gap_id, AIKnowledgeGap.user_id == user_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None

    row.status = status
    row.note = (note or "").strip()[:500] or None
    row.updated_at = datetime.utcnow()
    return row
