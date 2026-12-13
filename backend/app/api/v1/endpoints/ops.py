"""运营增强接口：欢迎语、消息尾巴、发送日志、平台级敏感词。

前三个走用户侧（要校验机器人归属），最后一个走管理后台（平台级）。
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_admin
from app.core.permissions import has_scope
from app.db.base import get_db
from app.models.bot import Bot
from app.models.ops import GlobalFilter, MessageTail, SendLog, WelcomeMessage
from app.models.user import User
from app.schemas.ops import (
    GlobalFilterCreate,
    GlobalFilterOut,
    GlobalFilterUpdate,
    SendLogList,
    SendLogOut,
    TailIn,
    TailOut,
    WelcomeCreate,
    WelcomeOut,
    WelcomeUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter()
admin_router = APIRouter()


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


def _loads(raw, default):
    if raw is None:
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        value = json.loads(raw)
        return value if isinstance(value, type(default)) else default
    except (TypeError, ValueError):
        return default


def _welcome_out(row: WelcomeMessage) -> WelcomeOut:
    return WelcomeOut(
        id=row.id,
        bot_id=row.bot_id,
        name=row.name,
        content=row.content,
        kind=row.kind or "text",
        extra_json=row.extra_json or "{}",
        trigger_events=_loads(row.trigger_events, []),
        scenes=row.scenes,
        delay_seconds=row.delay_seconds or 0,
        group_whitelist=row.group_whitelist,
        enabled=bool(row.enabled),
        trigger_count=row.trigger_count or 0,
        created_at=row.created_at,
    )


# ---------------------------------------------------------------- 欢迎语


@router.get("/welcome", response_model=list[WelcomeOut])
async def list_welcome(
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, current_user, db)
    rows = (
        await db.execute(
            select(WelcomeMessage)
            .where(WelcomeMessage.bot_id == bot_id)
            .order_by(WelcomeMessage.id.desc())
        )
    ).scalars().all()
    return [_welcome_out(r) for r in rows]


@router.post("/welcome", response_model=WelcomeOut, status_code=status.HTTP_201_CREATED)
async def create_welcome(
    payload: WelcomeCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(payload.bot_id, current_user, db)
    if payload.kind == "card":
        try:
            extra = json.loads(payload.extra_json or "{}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="extra_json 不是合法 JSON") from exc
        if not extra.get("card"):
            raise HTTPException(status_code=400, detail="卡片消息需要提供 extra_json.card")

    row = WelcomeMessage(
        bot_id=payload.bot_id,
        name=payload.name,
        content=payload.content,
        kind=payload.kind,
        extra_json=payload.extra_json or "{}",
        trigger_events=json.dumps(payload.trigger_events or ["GROUP_ADD_ROBOT"], ensure_ascii=False),
        scenes=payload.scenes,
        delay_seconds=payload.delay_seconds,
        group_whitelist=payload.group_whitelist,
        enabled=payload.enabled,
        trigger_count=0,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _welcome_out(row)


@router.patch("/welcome/{welcome_id}", response_model=WelcomeOut)
async def update_welcome(
    welcome_id: int,
    payload: WelcomeUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(WelcomeMessage, welcome_id)
    if row is None:
        raise HTTPException(status_code=404, detail="欢迎语不存在")
    await _owned_bot(row.bot_id, current_user, db)

    data = payload.model_dump(exclude_unset=True)
    if "trigger_events" in data and data["trigger_events"] is not None:
        row.trigger_events = json.dumps(data.pop("trigger_events"), ensure_ascii=False)
    for key, value in data.items():
        setattr(row, key, value)

    await db.commit()
    await db.refresh(row)
    return _welcome_out(row)


@router.delete("/welcome/{welcome_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_welcome(
    welcome_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(WelcomeMessage, welcome_id)
    if row is None:
        return
    await _owned_bot(row.bot_id, current_user, db)
    await db.delete(row)
    await db.commit()


# ---------------------------------------------------------------- 消息尾巴


@router.get("/tail", response_model=TailOut)
async def get_tail(
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, current_user, db)
    row = (
        await db.execute(
            select(MessageTail).where(MessageTail.bot_id == bot_id).order_by(MessageTail.id.asc())
        )
    ).scalars().first()
    if row is None:
        return TailOut(bot_id=bot_id, enabled=False)
    return TailOut(
        bot_id=bot_id,
        content=row.content,
        position=row.position or "append",
        kinds=row.kinds,
        separator=row.separator if row.separator is not None else "\n\n",
        enabled=bool(row.enabled),
        updated_at=row.updated_at,
    )


@router.put("/tail", response_model=TailOut)
async def save_tail(
    payload: TailIn,
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """一个机器人只有一条尾巴，所以这里是 upsert 语义。"""
    await _owned_bot(bot_id, current_user, db)
    row = (
        await db.execute(
            select(MessageTail).where(MessageTail.bot_id == bot_id).order_by(MessageTail.id.asc())
        )
    ).scalars().first()

    if row is None:
        row = MessageTail(bot_id=bot_id)
        db.add(row)

    row.content = payload.content
    row.position = payload.position
    row.kinds = payload.kinds
    row.separator = payload.separator
    # 内容为空视为关闭
    row.enabled = bool(payload.enabled and payload.content.strip())

    await db.commit()
    await db.refresh(row)
    return TailOut(
        bot_id=bot_id,
        content=row.content,
        position=row.position,
        kinds=row.kinds,
        separator=row.separator,
        enabled=bool(row.enabled),
        updated_at=row.updated_at,
    )


# ---------------------------------------------------------------- 发送日志


@router.get("/send-logs", response_model=SendLogList)
async def list_send_logs(
    bot_id: int = Query(...),
    log_status: str | None = Query(None, alias="status"),
    scene: str | None = None,
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, current_user, db)

    cond = [SendLog.bot_id == bot_id]
    if log_status in ("success", "failed"):
        cond.append(SendLog.status == log_status)
    if scene in ("group", "c2c", "channel"):
        cond.append(SendLog.scene == scene)

    total = (await db.execute(select(func.count(SendLog.id)).where(*cond))).scalar_one()
    success = (
        await db.execute(
            select(func.count(SendLog.id)).where(*cond, SendLog.status == "success")
        )
    ).scalar_one()
    failed = (
        await db.execute(
            select(func.count(SendLog.id)).where(*cond, SendLog.status == "failed")
        )
    ).scalar_one()

    rows = (
        await db.execute(
            select(SendLog).where(*cond).order_by(SendLog.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()

    return SendLogList(
        total=total,
        success=success,
        failed=failed,
        items=[
            SendLogOut(
                id=r.id,
                scene=r.scene,
                target=r.target,
                kind=r.kind,
                msg_type=r.msg_type or 0,
                content=r.content,
                passive=bool(r.passive),
                msg_seq=r.msg_seq,
                status=r.status,
                error_code=r.error_code,
                error=r.error,
                qq_msg_id=r.qq_msg_id,
                latency_ms=r.latency_ms,
                created_at=r.created_at,
            )
            for r in rows
        ],
    )


# ---------------------------------------------------------------- 平台级敏感词（管理员）


def _gf_out(row: GlobalFilter) -> GlobalFilterOut:
    return GlobalFilterOut(
        id=row.id,
        word=row.word,
        action=row.action or "block",
        replacement=row.replacement,
        note=row.note,
        enabled=bool(row.enabled),
        trigger_count=row.trigger_count or 0,
        last_hit_at=row.last_hit_at,
        created_at=row.created_at,
    )


@admin_router.get("/global-filters", response_model=list[GlobalFilterOut])
async def list_global_filters(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(select(GlobalFilter).order_by(GlobalFilter.id.desc()))
    ).scalars().all()
    return [_gf_out(r) for r in rows]


@admin_router.post(
    "/global-filters", response_model=GlobalFilterOut, status_code=status.HTTP_201_CREATED
)
async def create_global_filter(
    payload: GlobalFilterCreate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "global_filters.write"):
        raise HTTPException(status_code=403, detail="缺少 global_filters.write 权限")
    if payload.action == "replace" and not payload.replacement:
        raise HTTPException(status_code=400, detail="选择替换时必须给出替换文本")

    row = GlobalFilter(
        word=payload.word,
        action=payload.action,
        replacement=payload.replacement,
        note=payload.note,
        enabled=payload.enabled,
        trigger_count=0,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _gf_out(row)


@admin_router.patch("/global-filters/{filter_id}", response_model=GlobalFilterOut)
async def update_global_filter(
    filter_id: int,
    payload: GlobalFilterUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "global_filters.write"):
        raise HTTPException(status_code=403, detail="缺少 global_filters.write 权限")
    row = await db.get(GlobalFilter, filter_id)
    if row is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    if row.action == "replace" and not row.replacement:
        raise HTTPException(status_code=400, detail="选择替换时必须给出替换文本")
    await db.commit()
    await db.refresh(row)
    return _gf_out(row)


@admin_router.delete("/global-filters/{filter_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_global_filter(
    filter_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "global_filters.write"):
        raise HTTPException(status_code=403, detail="缺少 global_filters.write 权限")
    row = await db.get(GlobalFilter, filter_id)
    if row is None:
        return
    await db.delete(row)
    await db.commit()
