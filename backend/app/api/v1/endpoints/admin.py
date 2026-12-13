"""管理后台。

所有接口都要 ``require_admin``。这里尽量只做「读聚合 + 改状态」，
不替用户改业务数据。

统计口径：
- 消息量来自 ``message_quota_usage``（按天累计的真实收发）
- 事件分布来自 ``bot_events``（近 7 天按类型聚合）
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.core.audit import record_audit
from app.core.config import settings
from app.core.permissions import has_scope
from app.core.security import get_password_hash
from app.db.base import get_db
from app.models.admin import Announcement, SystemConfig
from app.models.bot import Bot, BotStatus
from app.models.event import BotEvent, MessageQuotaUsage
from app.models.plugin import Plugin, PluginInstall, PluginStatus
from app.models.user import User, UserRole
from app.schemas.admin import (
    AdminBotList,
    AdminBotOut,
    AdminBotUpdate,
    AdminDashboardOut,
    AdminEventList,
    AdminEventOut,
    AdminPasswordResetIn,
    AdminPluginList,
    AdminPluginOut,
    AdminPluginUpdate,
    AdminUserList,
    AdminUserOut,
    AdminUserUpdate,
    AnnouncementCreate,
    AnnouncementOut,
    EventBucket,
    PluginRejectIn,
    SystemConfigOut,
    SystemConfigUpdate,
    TrendPoint,
)

logger = logging.getLogger(__name__)
router = APIRouter()

CONFIG_KEYS = (
    "site_name",
    "icp_number",
    "allow_register",
    # 易支付商户配置（payments.py 会读这些键）
    "yipay_gateway",
    "yipay_pid",
    "yipay_key",
    "yipay_channel",
    "yipay_return_url",
    "yipay_submit_path",
    "yipay_platform_public_key",
    "yipay_customer_public_key",
    "yipay_merchant_private_key",
)

#: 回显时打码的键：密钥不该在管理后台明文出现
SECRET_CONFIG_KEYS = {"yipay_key", "yipay_merchant_private_key"}


async def _require(db: AsyncSession, user: User, scope: str) -> None:
    """细粒度权限检查。

    超级管理员（admin 角色且没有任何权限记录）直接放行；
    受限运营按 scope 判，缺权限直接 403 并告诉他要什么。
    """
    if not await has_scope(db, user, scope):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"缺少 {scope} 权限，请联系超级管理员分配",
        )


def _status_of(value) -> str:
    return value.value if hasattr(value, "value") else str(value or "")


# ---------------------------------------------------------------- 仪表盘


@router.get("/dashboard", response_model=AdminDashboardOut)
async def dashboard(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.utcnow()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timedelta(days=6)

    total_users = (await db.execute(select(func.count(User.id)))).scalar_one()
    new_users_today = (
        await db.execute(select(func.count(User.id)).where(User.created_at >= today_start))
    ).scalar_one()
    active_users = (
        await db.execute(select(func.count(User.id)).where(User.is_active.is_(True)))
    ).scalar_one()

    total_bots = (await db.execute(select(func.count(Bot.id)))).scalar_one()
    bots_active = (
        await db.execute(
            select(func.count(Bot.id)).where(Bot.status == BotStatus.ACTIVE)
        )
    ).scalar_one()
    bots_ws = (
        await db.execute(select(func.count(Bot.id)).where(Bot.transport == "websocket"))
    ).scalar_one()
    bots_callback_ok = (
        await db.execute(
            select(func.count(Bot.id)).where(Bot.callback_verified.is_(True))
        )
    ).scalar_one()

    total_plugins = (await db.execute(select(func.count(Plugin.id)))).scalar_one()
    plugins_pending = (
        await db.execute(
            select(func.count(Plugin.id)).where(Plugin.status == PluginStatus.REVIEWING)
        )
    ).scalar_one()
    plugins_online = (
        await db.execute(
            select(func.count(Plugin.id)).where(Plugin.status == PluginStatus.ONLINE)
        )
    ).scalar_one()
    total_installs = (await db.execute(select(func.count(PluginInstall.id)))).scalar_one()

    events_today = (
        await db.execute(
            select(func.count(BotEvent.id)).where(BotEvent.created_at >= today_start)
        )
    ).scalar_one()
    events_failed_today = (
        await db.execute(
            select(func.count(BotEvent.id)).where(
                BotEvent.created_at >= today_start, BotEvent.status == "failed"
            )
        )
    ).scalar_one()

    # 近 7 天消息趋势
    trend_rows = (
        await db.execute(
            select(
                MessageQuotaUsage.day,
                func.coalesce(func.sum(MessageQuotaUsage.received), 0),
                func.coalesce(func.sum(MessageQuotaUsage.sent), 0),
            )
            .where(MessageQuotaUsage.day >= week_start.strftime("%Y-%m-%d"))
            .group_by(MessageQuotaUsage.day)
            .order_by(MessageQuotaUsage.day)
        )
    ).all()
    trend = [
        TrendPoint(day=row[0], received=int(row[1] or 0), sent=int(row[2] or 0))
        for row in trend_rows
    ]

    # 近 7 天事件分布
    dist_rows = (
        await db.execute(
            select(BotEvent.event_type, func.count(BotEvent.id).label("c"))
            .where(BotEvent.created_at >= week_start)
            .group_by(BotEvent.event_type)
            .order_by(desc("c"))
            .limit(10)
        )
    ).all()
    distribution = [EventBucket(event_type=row[0], count=int(row[1])) for row in dist_rows]

    # 最近事件
    recent_rows = (
        await db.execute(
            select(BotEvent, Bot.bot_appid)
            .join(Bot, Bot.id == BotEvent.bot_id, isouter=True)
            .order_by(BotEvent.id.desc())
            .limit(10)
        )
    ).all()
    recent = [
        AdminEventOut(
            id=e.id,
            bot_id=e.bot_id,
            bot_appid=appid,
            event_type=e.event_type,
            scene=e.scene,
            status=e.status,
            source=e.source,
            content=(e.content or "")[:120],
            author_name=e.author_name,
            reply_summary=e.reply_summary,
            error=e.error,
            latency_ms=e.latency_ms,
            created_at=e.created_at,
        )
        for e, appid in recent_rows
    ]

    return AdminDashboardOut(
        users={
            "total": total_users,
            "new_today": new_users_today,
            "active": active_users,
        },
        bots={
            "total": total_bots,
            "active": bots_active,
            "websocket": bots_ws,
            "callback_verified": bots_callback_ok,
        },
        plugins={
            "total": total_plugins,
            "pending": plugins_pending,
            "online": plugins_online,
            "installs": total_installs,
        },
        events={
            "today": events_today,
            "failed_today": events_failed_today,
        },
        message_trend=trend,
        event_distribution=distribution,
        recent_events=recent,
    )


# ---------------------------------------------------------------- 用户


@router.get("/users", response_model=AdminUserList)
async def list_users(
    q: str | None = None,
    role: str | None = None,
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    cond = []
    if q:
        cond.append(User.username.ilike(f"%{q}%"))
    if role and role in ("user", "agent", "admin"):
        cond.append(User.role == UserRole(role))

    total = (
        await db.execute(select(func.count(User.id)).where(*cond))
    ).scalar_one() if cond else (await db.execute(select(func.count(User.id)))).scalar_one()

    rows = (
        await db.execute(
            select(User).where(*cond).order_by(User.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()

    # 机器人数量按用户聚合一次，避免 N+1
    counts = dict(
        (
            await db.execute(
                select(Bot.user_id, func.count(Bot.id)).group_by(Bot.user_id)
            )
        ).all()
    )

    items = [
        AdminUserOut(
            id=u.id,
            username=u.username,
            email=u.email,
            role=_status_of(u.role),
            balance=u.balance or 0.0,
            is_active=bool(u.is_active),
            bot_count=int(counts.get(u.id, 0)),
            created_at=u.created_at,
        )
        for u in rows
    ]
    return AdminUserList(total=total, items=items)


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def update_user(
    user_id: int,
    payload: AdminUserUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "users.write")
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    if payload.role is not None:
        if user.id == current_user.id and payload.role != UserRole.ADMIN:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不能取消自己的管理员权限，请让另一个管理员操作",
            )
        user.role = payload.role
    if payload.balance is not None:
        user.balance = payload.balance
    if payload.is_active is not None:
        if user.id == current_user.id and not payload.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="不能禁用自己的账号"
            )
        user.is_active = payload.is_active

    await db.commit()
    await db.refresh(user)

    bot_count = (
        await db.execute(select(func.count(Bot.id)).where(Bot.user_id == user.id))
    ).scalar_one()
    return AdminUserOut(
        id=user.id,
        username=user.username,
        email=user.email,
        role=_status_of(user.role),
        balance=user.balance or 0.0,
        is_active=bool(user.is_active),
        bot_count=bot_count,
        created_at=user.created_at,
    )


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "users.write")
    if user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能删除自己")
    user = await db.get(User, user_id)
    if user is None:
        return
    # 机器人、事件、插件安装都带 ondelete CASCADE，跟着一起走
    await db.delete(user)
    await db.commit()


# ---------------------------------------------------------------- 机器人


@router.get("/bots", response_model=AdminBotList)
async def list_bots(
    q: str | None = None,
    transport: str | None = None,
    status_filter: str | None = Query(None, alias="status"),
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    cond = []
    if q:
        cond.append(Bot.bot_appid.ilike(f"%{q}%"))
    if transport in ("webhook", "websocket"):
        cond.append(Bot.transport == transport)
    if status_filter in ("active", "inactive", "trial", "expired"):
        cond.append(Bot.status == BotStatus(status_filter))

    base = select(func.count(Bot.id))
    total = (await db.execute(base.where(*cond) if cond else base)).scalar_one()

    rows = (
        await db.execute(
            select(Bot, User.username)
            .join(User, User.id == Bot.user_id, isouter=True)
            .where(*cond)
            .order_by(Bot.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).all()

    items = [
        AdminBotOut(
            id=b.id,
            user_id=b.user_id,
            owner=owner,
            appid=b.bot_appid,
            name=b.bot_name,
            remark=b.remark,
            status=_status_of(b.status),
            transport=getattr(b, "transport", "webhook") or "webhook",
            ws_status=getattr(b, "ws_status", "offline") or "offline",
            callback_verified=bool(b.callback_verified),
            message_received=b.message_received or 0,
            message_sent=b.message_sent or 0,
            last_event_at=b.last_event_at,
            last_error=b.last_error,
            created_at=b.created_at,
        )
        for b, owner in rows
    ]
    return AdminBotList(total=total, items=items)


@router.patch("/bots/{bot_id}", response_model=AdminBotOut)
async def update_bot(
    bot_id: int,
    payload: AdminBotUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "bots.write")
    bot = await db.get(Bot, bot_id)
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    if payload.status is not None:
        bot.status = BotStatus(payload.status)
        await db.commit()
        await db.refresh(bot)

    owner = (await db.execute(select(User.username).where(User.id == bot.user_id))).scalar_one_or_none()
    return AdminBotOut(
        id=bot.id,
        user_id=bot.user_id,
        owner=owner,
        appid=bot.bot_appid,
        name=bot.bot_name,
        remark=bot.remark,
        status=_status_of(bot.status),
        transport=getattr(bot, "transport", "webhook") or "webhook",
        ws_status=getattr(bot, "ws_status", "offline") or "offline",
        callback_verified=bool(bot.callback_verified),
        message_received=bot.message_received or 0,
        message_sent=bot.message_sent or 0,
        last_event_at=bot.last_event_at,
        last_error=bot.last_error,
        created_at=bot.created_at,
    )


@router.delete("/bots/{bot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bot(
    bot_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "bots.write")
    bot = await db.get(Bot, bot_id)
    if bot is None:
        return
    await db.delete(bot)
    await db.commit()


# ---------------------------------------------------------------- 插件审核


def _plugin_out(row: Plugin) -> AdminPluginOut:
    return AdminPluginOut(
        id=row.id,
        name=row.name,
        slug=getattr(row, "slug", None),
        author=row.author,
        author_id=row.author_id,
        version=row.version or "1.0.0",
        description=row.description,
        runtime=getattr(row, "runtime", None) or "process",
        status=_status_of(row.status),
        install_count=row.install_count or 0,
        official=bool(getattr(row, "official", False)),
        reject_reason=getattr(row, "reject_reason", None),
        reviewed_at=getattr(row, "reviewed_at", None),
        created_at=row.created_at,
    )


@router.get("/plugins", response_model=AdminPluginList)
async def list_plugins(
    plugin_status: str | None = Query(None, alias="status"),
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    cond = []
    if plugin_status in ("reviewing", "online", "offline", "rejected"):
        cond.append(Plugin.status == PluginStatus(plugin_status))

    base = select(func.count(Plugin.id))
    total = (await db.execute(base.where(*cond) if cond else base)).scalar_one()
    rows = (
        await db.execute(
            select(Plugin)
            .where(*cond)
            .order_by(Plugin.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()
    return AdminPluginList(total=total, items=[_plugin_out(r) for r in rows])


@router.post("/plugins/{plugin_id}/approve", response_model=AdminPluginOut)
async def approve_plugin(
    plugin_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """通过审核 → 上架。"""
    await _require(db, current_user, "plugins.review")
    row = await db.get(Plugin, plugin_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件不存在")

    row.status = PluginStatus.ONLINE
    row.reviewed_at = datetime.utcnow()
    row.reviewed_by = current_user.id
    row.reject_reason = None
    await record_audit(
        db,
        user=current_user,
        action="plugin.approve",
        target=f"plugin:{row.id}",
        detail={"name": row.name, "slug": getattr(row, "slug", None)},
    )
    await db.commit()
    await db.refresh(row)
    return _plugin_out(row)


@router.post("/plugins/{plugin_id}/reject", response_model=AdminPluginOut)
async def reject_plugin(
    plugin_id: int,
    payload: PluginRejectIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """拒绝审核，原因会展示给开发者。"""
    await _require(db, current_user, "plugins.review")
    row = await db.get(Plugin, plugin_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件不存在")

    row.status = PluginStatus.REJECTED
    row.reject_reason = payload.reason
    row.reviewed_at = datetime.utcnow()
    row.reviewed_by = current_user.id
    await record_audit(
        db,
        user=current_user,
        action="plugin.reject",
        target=f"plugin:{row.id}",
        detail={"name": row.name, "reason": payload.reason},
    )
    await db.commit()
    await db.refresh(row)
    return _plugin_out(row)


@router.patch("/plugins/{plugin_id}", response_model=AdminPluginOut)
async def update_plugin(
    plugin_id: int,
    payload: AdminPluginUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """手动上下架。"""
    await _require(db, current_user, "plugins.review")
    row = await db.get(Plugin, plugin_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件不存在")
    if payload.status is not None:
        row.status = PluginStatus(payload.status)
        row.reviewed_at = datetime.utcnow()
        row.reviewed_by = current_user.id
    await db.commit()
    await db.refresh(row)
    return _plugin_out(row)


# ---------------------------------------------------------------- 全局事件


@router.get("/events", response_model=AdminEventList)
async def list_events(
    bot_id: int | None = None,
    event_type: str | None = None,
    event_status: str | None = Query(None, alias="status"),
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    cond = []
    if bot_id:
        cond.append(BotEvent.bot_id == bot_id)
    if event_type:
        cond.append(BotEvent.event_type == event_type)
    if event_status:
        cond.append(BotEvent.status == event_status)

    base = select(func.count(BotEvent.id))
    total = (await db.execute(base.where(*cond) if cond else base)).scalar_one()
    rows = (
        await db.execute(
            select(BotEvent, Bot.bot_appid)
            .join(Bot, Bot.id == BotEvent.bot_id, isouter=True)
            .where(*cond)
            .order_by(BotEvent.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).all()

    return AdminEventList(
        total=total,
        items=[
            AdminEventOut(
                id=e.id,
                bot_id=e.bot_id,
                bot_appid=appid,
                event_type=e.event_type,
                scene=e.scene,
                status=e.status,
                source=e.source,
                content=(e.content or "")[:200],
                author_name=e.author_name,
                reply_summary=e.reply_summary,
                error=e.error,
                latency_ms=e.latency_ms,
                created_at=e.created_at,
            )
            for e, appid in rows
        ],
    )


# ---------------------------------------------------------------- 公告


@router.get("/announcements", response_model=list[AnnouncementOut])
async def list_announcements(
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Announcement)
            .order_by(Announcement.priority.desc(), Announcement.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()
    return [
        AnnouncementOut(
            id=a.id,
            title=a.title,
            content=a.content,
            priority=a.priority or 0,
            enabled=bool(a.enabled),
            created_at=a.created_at,
            updated_at=a.updated_at,
        )
        for a in rows
    ]


@router.post("/announcements", response_model=AnnouncementOut, status_code=status.HTTP_201_CREATED)
async def create_announcement(
    payload: AnnouncementCreate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "announcements.write")
    row = Announcement(
        title=payload.title,
        content=payload.content,
        priority=payload.priority,
        enabled=payload.enabled,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return AnnouncementOut(
        id=row.id,
        title=row.title,
        content=row.content,
        priority=row.priority or 0,
        enabled=bool(row.enabled),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.delete("/announcements/{announcement_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_announcement(
    announcement_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "announcements.write")
    row = await db.get(Announcement, announcement_id)
    if row is None:
        return
    await db.delete(row)
    await db.commit()


# ---------------------------------------------------------------- 系统配置（KV）


async def _read_config(db: AsyncSession) -> dict:
    rows = (
        await db.execute(select(SystemConfig).where(SystemConfig.key.in_(CONFIG_KEYS)))
    ).scalars().all()
    data = {r.key: r.value for r in rows}

    # 密钥只回显打码值：管理后台能看出「配了/没配」，但拿不到明文
    key_value = (data.get("yipay_key") or settings.YIPAY_KEY or "").strip()
    priv_value = (data.get("yipay_merchant_private_key") or settings.YIPAY_MERCHANT_PRIVATE_KEY or "").strip()
    masked = f"{key_value[:3]}****{key_value[-3:]}" if len(key_value) > 6 else ("已配置" if key_value else None)
    priv_masked = ("已配置（%d 字符）" % len(priv_value)) if priv_value else None

    return {
        "site_name": data.get("site_name") or "QQ 机器人分发平台",
        "icp_number": data.get("icp_number") or None,
        "allow_register": (data.get("allow_register") or "true").lower() != "false",
        "yipay_gateway": data.get("yipay_gateway") or (settings.YIPAY_GATEWAY or None),
        "yipay_pid": data.get("yipay_pid") or (settings.YIPAY_PID or None),
        "yipay_key_masked": masked or None,
        "yipay_channel": data.get("yipay_channel") or (settings.YIPAY_CHANNEL or None),
        "yipay_return_url": data.get("yipay_return_url") or (settings.YIPAY_RETURN_URL or None),
        "yipay_submit_path": data.get("yipay_submit_path") or (settings.YIPAY_SUBMIT_PATH or None),
        "yipay_platform_public_key": data.get("yipay_platform_public_key")
        or (settings.YIPAY_PLATFORM_PUBLIC_KEY or None),
        "yipay_customer_public_key": data.get("yipay_customer_public_key")
        or (settings.YIPAY_CUSTOMER_PUBLIC_KEY or None),
        "yipay_merchant_private_key_masked": priv_masked,
    }


@router.get("/config", response_model=SystemConfigOut)
async def get_config(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    data = await _read_config(db)
    return SystemConfigOut(**data)


@router.patch("/config", response_model=SystemConfigOut)
async def update_config(
    payload: SystemConfigUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "config.write")
    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        if key not in CONFIG_KEYS:
            continue
        row = (
            await db.execute(select(SystemConfig).where(SystemConfig.key == key))
        ).scalar_one_or_none()
        text = json.dumps(value, ensure_ascii=False) if isinstance(value, bool) else str(value or "")
        if row is None:
            db.add(SystemConfig(key=key, value=text, description="管理后台可编辑"))
        else:
            row.value = text
    await db.commit()
    return SystemConfigOut(**(await _read_config(db)))


# ---------------------------------------------------------------- 管理员兜底改密


@router.post("/users/{user_id}/reset-password")
async def admin_reset_password(
    user_id: int,
    payload: AdminPasswordResetIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """直接给用户改密码。

    用户收不到重置邮件（没填邮箱 / SMTP 挂了）时的最后一条路，
    只返回 ok，不回明文，避免密码被顺手带出去。
    """
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    user.password_hash = get_password_hash(payload.new_password)
    user.updated_at = datetime.utcnow()
    await db.commit()

    logger.info(
        "管理员 %s 重置了用户 %s 的密码", current_user.username, user.username
    )
    return {"ok": True}
