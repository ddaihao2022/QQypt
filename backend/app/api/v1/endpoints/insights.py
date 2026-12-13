"""运营洞察：登录日志、审计日志、排行榜、更新日志、机器人资料历史。

只读为主，写操作只有「发布更新日志」。
"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_admin
from app.core.permissions import has_scope
from app.db.base import get_db
from app.models.admin import GlobalLog, UpdateLog
from app.models.audit import BotProfileHistory, LoginLog
from app.models.bot import Bot
from app.models.user import User

logger = logging.getLogger(__name__)
admin_router = APIRouter()
public_router = APIRouter()


def _as_naive(value) -> str | None:
    return value.isoformat() if value else None


# ---------------------------------------------------------------- 登录日志


class LoginLogOut(BaseModel):
    id: int
    user_id: int | None = None
    username: str
    ip: str | None = None
    user_agent: str | None = None
    success: bool = True
    reason: str | None = None
    created_at: datetime


class LoginLogList(BaseModel):
    total: int
    failed: int = 0
    items: list[LoginLogOut] = Field(default_factory=list)


@admin_router.get("/login-logs", response_model=LoginLogList)
async def list_login_logs(
    q: str | None = None,
    success: bool | None = None,
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "users.read"):
        raise HTTPException(status_code=403, detail="缺少 users.read 权限")

    cond = []
    if q:
        cond.append(LoginLog.username.ilike(f"%{q}%"))
    if success is not None:
        cond.append(LoginLog.success.is_(success))

    base = select(func.count(LoginLog.id))
    total = (await db.execute(base.where(*cond) if cond else base)).scalar_one()
    # 注意括号：`*(a if c else b)` 会把三元整体当成展开目标，必须先算出列表再展开
    failed_cond = cond + [LoginLog.success.is_(False)] if cond else [LoginLog.success.is_(False)]
    failed = (
        await db.execute(select(func.count(LoginLog.id)).where(*failed_cond))
    ).scalar_one()

    rows = (
        await db.execute(
            select(LoginLog)
            .where(*cond)
            .order_by(LoginLog.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()

    return LoginLogList(
        total=total,
        failed=failed,
        items=[
            LoginLogOut(
                id=r.id,
                user_id=r.user_id,
                username=r.username,
                ip=r.ip,
                user_agent=r.user_agent,
                success=bool(r.success),
                reason=r.reason,
                created_at=r.created_at,
            )
            for r in rows
        ],
    )


# ---------------------------------------------------------------- 审计日志


class AuditLogOut(BaseModel):
    id: int
    username: str | None = None
    action: str
    target: str | None = None
    detail: str | None = None
    ip_address: str | None = None
    created_at: datetime


class AuditLogList(BaseModel):
    total: int
    items: list[AuditLogOut] = Field(default_factory=list)


@admin_router.get("/audit-logs", response_model=AuditLogList)
async def list_audit_logs(
    action: str | None = None,
    q: str | None = None,
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "users.read"):
        raise HTTPException(status_code=403, detail="缺少 users.read 权限")

    cond = []
    if action:
        cond.append(GlobalLog.action.ilike(f"%{action}%"))
    if q:
        cond.append(GlobalLog.username.ilike(f"%{q}%"))

    base = select(func.count(GlobalLog.id))
    total = (await db.execute(base.where(*cond) if cond else base)).scalar_one()
    rows = (
        await db.execute(
            select(GlobalLog)
            .where(*cond)
            .order_by(GlobalLog.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()

    return AuditLogList(
        total=total,
        items=[
            AuditLogOut(
                id=r.id,
                username=r.username,
                action=r.action,
                target=r.target,
                detail=r.detail,
                ip_address=r.ip_address,
                created_at=r.created_at,
            )
            for r in rows
        ],
    )


# ---------------------------------------------------------------- 排行榜


class RankingItem(BaseModel):
    rank: int
    label: str
    sub: str | None = None
    value: int = 0


@admin_router.get("/rankings", response_model=list[RankingItem])
async def rankings(
    metric: str = Query("send", pattern="^(send|receive|bots|installs)$"),
    limit: int = Query(10, ge=1, le=50),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """send / receive 按机器人累计量；bots 按用户机器人数。"""
    items: list[RankingItem] = []

    if metric == "bots":
        rows = (
            await db.execute(
                select(User.username, func.count(Bot.id).label("c"))
                .join(Bot, Bot.user_id == User.id)
                .group_by(User.id)
                .order_by(desc("c"))
                .limit(limit)
            )
        ).all()
        for i, (username, count) in enumerate(rows, start=1):
            items.append(RankingItem(rank=i, label=username, value=int(count)))
        return items

    column = Bot.message_sent if metric == "send" else Bot.message_received
    rows = (
        await db.execute(
            select(Bot.bot_appid, Bot.bot_name, User.username, column)
            .join(User, User.id == Bot.user_id, isouter=True)
            .order_by(column.desc())
            .limit(limit)
        )
    ).all()
    for i, (appid, name, owner, value) in enumerate(rows, start=1):
        items.append(
            RankingItem(
                rank=i,
                label=name or appid,
                sub=f"{appid} · {owner or '未知'}",
                value=int(value or 0),
            )
        )
    return items


# ---------------------------------------------------------------- 更新日志


class UpdateLogIn(BaseModel):
    version: str = Field(..., min_length=1, max_length=20)
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1)


class UpdateLogOut(BaseModel):
    id: int
    version: str
    title: str
    content: str
    created_at: datetime


@admin_router.get("/update-logs", response_model=list[UpdateLogOut])
async def list_update_logs(
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(UpdateLog).order_by(UpdateLog.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()
    return [
        UpdateLogOut(
            id=r.id, version=r.version, title=r.title, content=r.content, created_at=r.created_at
        )
        for r in rows
    ]


@admin_router.post(
    "/update-logs", response_model=UpdateLogOut, status_code=status.HTTP_201_CREATED
)
async def create_update_log(
    payload: UpdateLogIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "announcements.write"):
        raise HTTPException(status_code=403, detail="缺少 announcements.write 权限")

    row = UpdateLog(version=payload.version, title=payload.title, content=payload.content)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return UpdateLogOut(
        id=row.id, version=row.version, title=row.title, content=row.content, created_at=row.created_at
    )


@admin_router.delete("/update-logs/{log_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_update_log(
    log_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not await has_scope(db, current_user, "announcements.write"):
        raise HTTPException(status_code=403, detail="缺少 announcements.write 权限")
    row = await db.get(UpdateLog, log_id)
    if row is None:
        return
    await db.delete(row)
    await db.commit()


@public_router.get("/updates", response_model=list[UpdateLogOut])
async def public_updates(
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """给用户看的更新日志（不需要登录）。"""
    rows = (
        await db.execute(select(UpdateLog).order_by(UpdateLog.id.desc()).limit(limit))
    ).scalars().all()
    return [
        UpdateLogOut(
            id=r.id, version=r.version, title=r.title, content=r.content, created_at=r.created_at
        )
        for r in rows
    ]


# ---------------------------------------------------------------- 资料历史


class ProfileHistoryOut(BaseModel):
    id: int
    bot_id: int
    name: str | None = None
    avatar: str | None = None
    appid: str | None = None
    status: str | None = None
    source: str | None = None
    note: str | None = None
    created_at: datetime


@public_router.get("/profile-history", response_model=list[ProfileHistoryOut])
async def profile_history(
    bot_id: int = Query(...),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """管理员可查任意机器人，普通用户只能查自己的。"""
    bot = await db.get(Bot, bot_id)
    if bot is None:
        raise HTTPException(status_code=404, detail="机器人不存在")

    is_admin = current_user.role.value == "admin" if hasattr(current_user.role, "value") else False
    if not is_admin and bot.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="机器人不存在")

    rows = (
        await db.execute(
            select(BotProfileHistory)
            .where(BotProfileHistory.bot_id == bot_id)
            .order_by(BotProfileHistory.id.desc())
            .limit(limit)
        )
    ).scalars().all()

    return [
        ProfileHistoryOut(
            id=r.id,
            bot_id=r.bot_id,
            name=r.name,
            avatar=r.avatar,
            appid=r.appid,
            status=r.status,
            source=r.source,
            note=r.note,
            created_at=r.created_at,
        )
        for r in rows
    ]
