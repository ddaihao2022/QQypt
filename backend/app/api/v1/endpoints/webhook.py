"""入站转发（用户自定义 HTTP 接口）。

注意：这里只管**配置**。QQ 的真实回调入口是 ``/api/v1/cb/{appid}``，
消息进来后由 dispatcher 依次尝试快捷回复 → 本模块配置的转发 → 插件 → 在线函数。
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.base import get_db
from app.models.bot import Bot
from app.models.user import User
from app.models.webhook import WebhookForward
from app.schemas.bot import ForwardCreate, ForwardOut

logger = logging.getLogger(__name__)
router = APIRouter()


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


def _to_out(row: WebhookForward) -> ForwardOut:
    try:
        events = json.loads(row.events or "[]")
    except (TypeError, ValueError):
        events = []
    return ForwardOut(
        id=row.id,
        bot_id=row.bot_id,
        target_url=row.target_url,
        events=events,
        enabled=bool(row.enabled),
        success_count=row.success_count or 0,
        fail_count=row.fail_count or 0,
        last_forward_at=row.last_forward_at,
    )


@router.get("/forwards", response_model=list[ForwardOut])
async def list_forwards(
    bot_id: int = Query(..., description="机器人 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    rows = (
        await db.execute(
            select(WebhookForward)
            .where(WebhookForward.bot_id == bot.id)
            .order_by(WebhookForward.id.desc())
        )
    ).scalars().all()
    return [_to_out(r) for r in rows]


@router.post("/forwards", response_model=ForwardOut, status_code=status.HTTP_201_CREATED)
async def create_forward(
    payload: ForwardCreate,
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    row = WebhookForward(
        bot_id=bot.id,
        target_url=payload.target_url,
        events=json.dumps(payload.events, ensure_ascii=False),
        enabled=payload.enabled,
        success_count=0,
        fail_count=0,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _to_out(row)


@router.patch("/forwards/{forward_id}", response_model=ForwardOut)
async def update_forward(
    forward_id: int,
    payload: ForwardCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(WebhookForward, forward_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="转发配置不存在")
    await _owned_bot(row.bot_id, current_user, db)

    row.target_url = payload.target_url
    row.events = json.dumps(payload.events, ensure_ascii=False)
    row.enabled = payload.enabled
    await db.commit()
    await db.refresh(row)
    return _to_out(row)


@router.delete("/forwards/{forward_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_forward(
    forward_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(WebhookForward, forward_id)
    if row is None:
        return
    await _owned_bot(row.bot_id, current_user, db)
    await db.delete(row)
    await db.commit()


@router.post("/forwards/{forward_id}/test", response_model=dict)
async def test_forward(
    forward_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """给目标地址发一条样例 payload，让用户先确认自己的接口能收。"""
    import httpx

    row = await db.get(WebhookForward, forward_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="转发配置不存在")
    bot = await _owned_bot(row.bot_id, current_user, db)

    sample = {
        "event_type": "C2C_MESSAGE_CREATE",
        "scene": "c2c",
        "content": "这是一条平台发出的测试消息",
        "msg_id": "test-msg-id",
        "user_openid": "test-openid",
        "author": "测试用户",
        "bot_appid": bot.bot_appid,
        "test": True,
    }
    try:
        async with httpx.AsyncClient(
            timeout=8.0, trust_env=settings.HTTP_TRUST_ENV
        ) as client:
            resp = await client.post(row.target_url, json=sample)
        return {
            "ok": resp.status_code < 400,
            "status_code": resp.status_code,
            "body": resp.text[:500],
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status_code": 0, "body": str(exc)[:300]}
