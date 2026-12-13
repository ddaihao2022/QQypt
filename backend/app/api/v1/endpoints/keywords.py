"""快捷回复与敏感词过滤。

用户核心功能之一：想改机器人说什么，不用碰代码，配一条规则就行。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.base import get_db
from app.models.bot import Bot
from app.models.keyword import FilterAction, KeywordFilter, KeywordReply, MatchType
from app.models.user import User
from app.schemas.keyword import (
    KeywordFilterCreate,
    KeywordFilterInfo,
    KeywordFilterUpdate,
    KeywordReplyCreate,
    KeywordReplyInfo,
    KeywordReplyUpdate,
    MatchTestRequest,
    MatchTestResult,
)

logger = logging.getLogger(__name__)
router = APIRouter()


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


def _validate_regex(pattern: str) -> None:
    try:
        re.compile(pattern)
    except re.error as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"正则表达式无效：{exc}"
        ) from exc


# ---------------------------------------------------------------- 快捷回复


@router.get("/replies", response_model=list[KeywordReplyInfo])
async def list_replies(
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    rows = (
        await db.execute(
            select(KeywordReply)
            .where(KeywordReply.bot_id == bot.id)
            .order_by(KeywordReply.priority.desc(), KeywordReply.id.desc())
        )
    ).scalars().all()
    return rows


@router.post("/replies", response_model=KeywordReplyInfo, status_code=status.HTTP_201_CREATED)
async def create_reply(
    payload: KeywordReplyCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(payload.bot_id, current_user, db)
    if payload.match_type == MatchType.REGEX:
        _validate_regex(payload.keyword)
    if payload.extra_json:
        try:
            json.loads(payload.extra_json)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="extra_json 必须是合法 JSON"
            ) from exc

    row = KeywordReply(
        bot_id=payload.bot_id,
        keyword=payload.keyword,
        reply=payload.reply,
        match_type=payload.match_type,
        reply_kind=payload.reply_kind,
        extra_json=payload.extra_json or "{}",
        priority=payload.priority,
        enabled=payload.enabled,
        scenes=payload.scenes,
        note=payload.note,
        trigger_count=0,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.patch("/replies/{reply_id}", response_model=KeywordReplyInfo)
async def update_reply(
    reply_id: int,
    payload: KeywordReplyUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(KeywordReply, reply_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="规则不存在")
    await _owned_bot(row.bot_id, current_user, db)

    data = payload.model_dump(exclude_unset=True)
    if data.get("match_type") == MatchType.REGEX or "keyword" in data:
        _validate_regex(data.get("keyword") or row.keyword)

    for key, value in data.items():
        setattr(row, key, value)

    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/replies/{reply_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_reply(
    reply_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(KeywordReply, reply_id)
    if row is None:
        return
    await _owned_bot(row.bot_id, current_user, db)
    await db.delete(row)
    await db.commit()


# ---------------------------------------------------------------- 敏感词


@router.get("/filters", response_model=list[KeywordFilterInfo])
async def list_filters(
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    return (
        await db.execute(
            select(KeywordFilter)
            .where(KeywordFilter.bot_id == bot.id)
            .order_by(KeywordFilter.id.desc())
        )
    ).scalars().all()


@router.post("/filters", response_model=KeywordFilterInfo, status_code=status.HTTP_201_CREATED)
async def create_filter(
    payload: KeywordFilterCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(payload.bot_id, current_user, db)
    if payload.action == FilterAction.REPLACE and not payload.replacement:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="选择「替换」时必须给出替换文本"
        )

    row = KeywordFilter(
        bot_id=payload.bot_id,
        word=payload.word,
        action=payload.action,
        replacement=payload.replacement,
        enabled=payload.enabled,
        trigger_count=0,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.patch("/filters/{filter_id}", response_model=KeywordFilterInfo)
async def update_filter(
    filter_id: int,
    payload: KeywordFilterUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(KeywordFilter, filter_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="规则不存在")
    await _owned_bot(row.bot_id, current_user, db)

    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, key, value)

    if row.action == FilterAction.REPLACE and not row.replacement:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="选择「替换」时必须给出替换文本"
        )

    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/filters/{filter_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_filter(
    filter_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(KeywordFilter, filter_id)
    if row is None:
        return
    await _owned_bot(row.bot_id, current_user, db)
    await db.delete(row)
    await db.commit()


# ---------------------------------------------------------------- 联调工具


@router.post("/test", response_model=MatchTestResult)
async def test_match(
    payload: MatchTestRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """在后台直接试：这段话进机器人会被过滤成什么、命中哪条规则。

    和线上分发用的是同一套判定逻辑，避免「后台好了线上不生效」。
    """
    from app.services.dispatcher import match_reply, apply_filters

    bot = await _owned_bot(payload.bot_id, current_user, db)
    trace: list[str] = []

    passed, text = await apply_filters(db, bot.id, payload.text, trace=trace)
    if not passed:
        return MatchTestResult(blocked=True, filtered_text=text, trace=trace)

    hit, matched_reply, scene_note = await match_reply(db, bot.id, text, payload.scene, trace=trace)
    return MatchTestResult(
        filtered_text=text,
        matched=hit is not None,
        reply_id=hit.id if hit else None,
        keyword=hit.keyword if hit else None,
        reply=hit.reply if hit else None,
        reply_kind=(hit.reply_kind.value if hit and hit.reply_kind else None),
        trace=trace + ([scene_note] if scene_note else []),
    )
