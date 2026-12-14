"""工作台汇总：一次请求把大屏要的数字全拿回来。

为什么单独一个接口而不是前端拼：
- 前端拼要打 6～8 个接口（机器人、关键词、规则、插件、事件、配额），首屏会抖；
- 「今日/近 7 日」的日界口径必须和后端一致（都用 UTC 的 ``YYYY-MM-DD``，
  与 ``message_quota_usage`` 落库时的口径完全相同），前端自己算容易差一天。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.base import get_db
from app.models.api_rule import CustomApiRule
from app.models.bot import Bot, BotStatus
from app.models.event import BotEvent, EventStatus, MessageQuotaUsage
from app.models.keyword import KeywordReply
from app.models.plugin import PluginInstall
from app.models.user import User
from app.schemas.workbench import (
    WorkbenchBot,
    WorkbenchCounts,
    WorkbenchDay,
    WorkbenchOut,
)
from app.services import message_quota
from app.services.quota_mail import warn_line as quota_warn_line

router = APIRouter()


def _today_key() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d")


def _online(bot: Bot) -> bool:
    """在线口径：WS 连着，或 Webhook 已经通过 QQ 的回调校验。"""
    transport = getattr(bot, "transport", "webhook") or "webhook"
    if transport == "websocket":
        return (getattr(bot, "ws_status", "offline") or "offline") == "online"
    return bool(bot.callback_verified)


@router.get("", response_model=WorkbenchOut)
async def workbench(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bots = (
        await db.execute(
            select(Bot).where(Bot.user_id == current_user.id).order_by(Bot.id.desc())
        )
    ).scalars().all()
    bot_ids = [b.id for b in bots]

    # ---- 近 7 天（含今天）的按天收发 ----
    today = datetime.utcnow().date()
    days = [(today - timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(6, -1, -1)]
    usage: dict[str, tuple[int, int]] = {}
    if bot_ids:
        rows = await db.execute(
            select(
                MessageQuotaUsage.day,
                func.coalesce(func.sum(MessageQuotaUsage.received), 0),
                func.coalesce(func.sum(MessageQuotaUsage.sent), 0),
            )
            .where(
                MessageQuotaUsage.bot_id.in_(bot_ids),
                MessageQuotaUsage.day >= days[0],
            )
            .group_by(MessageQuotaUsage.day)
        )
        usage = {row[0]: (int(row[1] or 0), int(row[2] or 0)) for row in rows}

    series = [
        WorkbenchDay(day=day, received=usage.get(day, (0, 0))[0], sent=usage.get(day, (0, 0))[1])
        for day in days
    ]

    # ---- 各模块数量 ----
    async def _count(stmt) -> int:
        return int((await db.execute(stmt)).scalar_one() or 0)

    if bot_ids:
        keywords = await _count(
            select(func.count(KeywordReply.id)).where(
                KeywordReply.bot_id.in_(bot_ids), KeywordReply.enabled.is_(True)
            )
        )
        api_rules = await _count(
            select(func.count(CustomApiRule.id)).where(
                CustomApiRule.bot_id.in_(bot_ids), CustomApiRule.enabled.is_(True)
            )
        )
        plugins = await _count(
            select(func.count(PluginInstall.id)).where(
                PluginInstall.bot_id.in_(bot_ids), PluginInstall.enabled.is_(True)
            )
        )
    else:
        keywords = api_rules = plugins = 0

    today_received, today_sent = usage.get(_today_key(), (0, 0))
    week_messages = sum(item.received + item.sent for item in series)
    active = [b for b in bots if b.status == BotStatus.ACTIVE]

    # 账户共享额度池：所有机器人通用，专属池不够时才落这里
    account_pool = await message_quota.snapshot(db, current_user.id)

    # 今天处理失败的事件（响应异常 / 发送失败），只统计消息类
    failed_today = 0
    if bot_ids:
        day_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        failed_today = int(
            (
                await db.execute(
                    select(func.count(BotEvent.id)).where(
                        BotEvent.bot_id.in_(bot_ids),
                        BotEvent.status == EventStatus.FAILED.value,
                        BotEvent.created_at >= day_start,
                    )
                )
            ).scalar_one()
            or 0
        )

    # 配额告警：过预警线或已用尽
    quota_alerts = sum(
        1
        for b in active
        if int(b.quota or 0) > 0
        and int(b.quota_used or 0) >= quota_warn_line(int(b.quota))
    )

    counts = WorkbenchCounts(
        bots=len(bots),
        online_bots=sum(1 for b in active if _online(b)),
        keywords=keywords,
        api_rules=api_rules,
        plugins=plugins,
        today_received=today_received,
        today_sent=today_sent,
        today_messages=today_received + today_sent,
        week_messages=week_messages,
        quota=sum(int(b.quota or 0) for b in bots),
        quota_used=sum(int(b.quota_used or 0) for b in bots),
        account_quota=account_pool["balance"],
        account_quota_used=account_pool["total_used"],
        failed_today=failed_today,
        quota_alerts=quota_alerts,
    )

    # ---- 每台机器人今天的状态 ----
    per_bot: dict[int, tuple[int, int]] = {}
    if bot_ids:
        rows = await db.execute(
            select(
                MessageQuotaUsage.bot_id,
                MessageQuotaUsage.received,
                MessageQuotaUsage.sent,
            ).where(
                MessageQuotaUsage.bot_id.in_(bot_ids),
                MessageQuotaUsage.day == _today_key(),
            )
        )
        per_bot = {row[0]: (int(row[1] or 0), int(row[2] or 0)) for row in rows}

    bot_cards = [
        WorkbenchBot(
            id=b.id,
            name=b.bot_name or b.bot_appid,
            appid=b.bot_appid,
            transport=getattr(b, "transport", "webhook") or "webhook",
            online=_online(b),
            status=b.status.value if hasattr(b.status, "value") else str(b.status),
            today_received=per_bot.get(b.id, (0, 0))[0],
            today_sent=per_bot.get(b.id, (0, 0))[1],
            quota=int(b.quota or 0),
            quota_used=int(b.quota_used or 0),
            last_event_at=b.last_event_at,
        )
        for b in bots
    ]

    if not bots:
        hint = "还没有机器人，先绑定一个再回来看数据"
    elif counts.online_bots == 0:
        hint = "机器人都不在线：WebSocket 会自己重连，Webhook 需要先收到 QQ 的回调校验"
    elif counts.today_messages == 0:
        hint = "机器人在线，但今天还没有消息进出"
    else:
        hint = f"今天已收发 {counts.today_messages} 条，{counts.online_bots} 台机器人在线"

    # 有异常就补一句，别让用户自己去翻事件列表
    extras: list[str] = []
    if counts.failed_today:
        extras.append(f"{counts.failed_today} 条事件处理失败")
    if counts.quota_alerts:
        extras.append(f"{counts.quota_alerts} 台机器人配额告警")
    if extras:
        hint = f"{hint}；" + "，".join(extras)

    return WorkbenchOut(
        username=current_user.username,
        role=(
            current_user.role.value
            if hasattr(current_user.role, "value")
            else str(current_user.role)
        ),
        email_verified=bool(current_user.email_verified),
        counts=counts,
        series=series,
        bots=bot_cards,
        hint=hint,
    )
