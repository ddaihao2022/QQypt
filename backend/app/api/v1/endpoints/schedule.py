"""定时消息接口。

全部走用户侧（要校验机器人归属）。真正发送在 ``app.services.scheduler``，
这里只负责配置、排期计算和「立即执行」。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.base import get_db
from app.models.bot import Bot
from app.models.schedule import ScheduledMessage
from app.models.user import User
from app.schemas.schedule import (
    ScheduleCreate,
    ScheduleOut,
    ScheduleToggle,
    ScheduleUpdate,
)
from app.services import scheduler as scheduler_service

logger = logging.getLogger(__name__)

router = APIRouter()


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


def _to_out(row: ScheduledMessage) -> ScheduleOut:
    return ScheduleOut(
        id=row.id,
        bot_id=row.bot_id,
        name=row.name,
        content=row.content,
        kind=row.kind or "text",
        extra_json=row.extra_json or "{}",
        scene=row.scene or "group",
        target=row.target,
        schedule_type=row.schedule_type or "interval",
        interval_minutes=row.interval_minutes,
        daily_time=row.daily_time,
        cron_expr=row.cron_expr,
        enabled=bool(row.enabled),
        next_run_at=row.next_run_at,
        last_run_at=row.last_run_at,
        last_result=row.last_result,
        run_count=row.run_count or 0,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _next_run_or_400(row: ScheduledMessage, now: datetime | None = None) -> datetime:
    """排期算不出来就是配置错，回 400 + 人话，而不是 500。"""
    try:
        return scheduler_service.compute_next_run(row, now or datetime.now())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _check_extra(kind: str, extra_json: str | None) -> None:
    try:
        extra = json.loads(extra_json or "{}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="附加参数不是合法 JSON") from exc
    if not isinstance(extra, dict):
        raise HTTPException(status_code=400, detail="附加参数必须是 JSON 对象")
    if kind == "card" and not extra.get("card"):
        raise HTTPException(
            status_code=400, detail="卡片消息需要提供 extra_json.card"
        )


async def _get_owned_row(schedule_id: int, user: User, db: AsyncSession) -> ScheduledMessage:
    row = await db.get(ScheduledMessage, schedule_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="定时消息不存在")
    await _owned_bot(row.bot_id, user, db)
    return row


# ---------------------------------------------------------------- 列表 / 创建


@router.get("", response_model=list[ScheduleOut])
async def list_schedules(
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, current_user, db)
    rows = (
        await db.execute(
            select(ScheduledMessage)
            .where(ScheduledMessage.bot_id == bot_id)
            .order_by(ScheduledMessage.id.desc())
        )
    ).scalars().all()
    return [_to_out(r) for r in rows]


@router.post("", response_model=ScheduleOut, status_code=status.HTTP_201_CREATED)
async def create_schedule(
    payload: ScheduleCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(payload.bot_id, current_user, db)
    _check_extra(payload.kind, payload.extra_json)

    row = ScheduledMessage(
        bot_id=payload.bot_id,
        name=payload.name,
        content=payload.content,
        kind=payload.kind,
        extra_json=payload.extra_json or "{}",
        scene=payload.scene,
        target=payload.target.strip(),
        schedule_type=payload.schedule_type,
        interval_minutes=payload.interval_minutes,
        daily_time=(payload.daily_time or "").strip() or None,
        cron_expr=(payload.cron_expr or "").strip() or None,
        enabled=payload.enabled,
        run_count=0,
    )
    # 创建就算好第一次的执行时间；停用的规则不排期
    row.next_run_at = _next_run_or_400(row) if row.enabled else None

    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _to_out(row)


# ---------------------------------------------------------------- 更新 / 删除


@router.patch("/{schedule_id}", response_model=ScheduleOut)
async def update_schedule(
    schedule_id: int,
    payload: ScheduleUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_owned_row(schedule_id, current_user, db)

    data = payload.model_dump(exclude_unset=True)
    for key in ("daily_time", "cron_expr", "target"):
        if key in data and isinstance(data[key], str):
            data[key] = data[key].strip() or None

    kind = data.get("kind", row.kind or "text")
    extra_json = data.get("extra_json", row.extra_json)
    if "kind" in data or "extra_json" in data:
        _check_extra(kind, extra_json)

    for key, value in data.items():
        setattr(row, key, value)

    # 任何改动都重算一次排期：改内容不改时间也顺手对齐到下一个窗口
    row.next_run_at = _next_run_or_400(row) if row.enabled else None

    await db.commit()
    await db.refresh(row)
    return _to_out(row)


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(
    schedule_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_owned_row(schedule_id, current_user, db)
    await db.delete(row)
    await db.commit()


# ---------------------------------------------------------------- 立即执行


@router.post("/{schedule_id}/run", response_model=ScheduleOut)
async def run_schedule(
    schedule_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """立刻发一次。写 last_run_at / run_count，但不动原有排期。"""
    await _get_owned_row(schedule_id, current_user, db)
    # 先放掉这条读事务：调度器会用自己的连接写库，SQLite 下容易撞锁
    await db.rollback()

    ok, result = await scheduler_service.fire_once(schedule_id, manual=True)
    logger.info("定时消息 %s 手动执行：%s / %s", schedule_id, ok, result)

    row = (
        await db.execute(
            select(ScheduledMessage).where(ScheduledMessage.id == schedule_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="定时消息不存在")
    return _to_out(row)


# ---------------------------------------------------------------- 启停


@router.post("/{schedule_id}/toggle", response_model=ScheduleOut)
async def toggle_schedule(
    schedule_id: int,
    payload: ScheduleToggle,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_owned_row(schedule_id, current_user, db)

    row.enabled = payload.enabled
    if payload.enabled:
        row.next_run_at = _next_run_or_400(row)
    else:
        row.next_run_at = None

    await db.commit()
    await db.refresh(row)
    return _to_out(row)
