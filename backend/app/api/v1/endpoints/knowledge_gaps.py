"""知识盲区雷达：聚合、列表与状态更新。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.base import get_db
from app.models.bot import Bot
from app.models.user import User
from app.schemas.ai_chat import AIKnowledgeGapOut, AIKnowledgeGapUpdateIn
from app.services import ai_knowledge_gaps

router = APIRouter()


@router.get("/ai/knowledge/gaps", summary="知识盲区聚合与列表")
async def list_knowledge_gaps(
    bot_id: int | None = Query(None, description="只看某台机器人"),
    gap_status: str | None = Query(None, alias="status", description="open/resolved/ignored"),
    days: int = Query(30, ge=1, le=365, description="最近多少天（UTC 自然日回溯）"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """一次返回聚合统计与分页列表。

    聚合不受分页影响；列表按时间倒序。``status`` 用别名避免与 SQLAlchemy 关键字冲突。
    """
    if bot_id is not None:
        bot = (
            await db.execute(
                _select_bot(bot_id, user.id)
            )
        ).scalar_one_or_none()
        if bot is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在或不属于你"
            )

    stats = await ai_knowledge_gaps.aggregate(
        db, user_id=user.id, bot_id=bot_id, days=days
    )
    total, rows = await ai_knowledge_gaps.list_gaps(
        db,
        user_id=user.id,
        bot_id=bot_id,
        status=gap_status,
        days=days,
        skip=skip,
        limit=limit,
    )

    # 机器人名字批量查，避免列表里 N+1
    bot_ids = {r.bot_id for r in rows}
    bot_names: dict[int, str] = {}
    if bot_ids:
        bots = (
            await db.execute(
                _select_bot_names(bot_ids)
            )
        ).scalars().all()
        bot_names = {b.id: (b.remark or b.bot_name or b.bot_appid) for b in bots}

    return {
        "stats": stats,
        "total": total,
        "items": [
            {
                **AIKnowledgeGapOut.model_validate(r).model_dump(),
                "bot_name": bot_names.get(r.bot_id, f"#{r.bot_id}"),
            }
            for r in rows
        ],
    }


@router.patch("/ai/knowledge/gaps/{gap_id}", response_model=AIKnowledgeGapOut, summary="更新盲区状态")
async def update_knowledge_gap(
    gap_id: int,
    payload: AIKnowledgeGapUpdateIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把一条盲区标成已解决 / 误报，可附处理备注；只允许本人操作。"""
    row = await ai_knowledge_gaps.update_status(
        db,
        gap_id=gap_id,
        user_id=user.id,
        status=payload.status,
        note=payload.note,
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="盲区记录不存在"
        )
    await db.commit()
    await db.refresh(row)
    return AIKnowledgeGapOut.model_validate(row)


def _select_bot(bot_id: int, user_id: int):
    return select(Bot).where(Bot.id == bot_id, Bot.user_id == user_id)


def _select_bot_names(bot_ids: set[int]):
    return select(Bot).where(Bot.id.in_(bot_ids))
