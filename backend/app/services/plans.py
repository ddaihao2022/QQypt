"""套餐用量与订阅的服务层。

三件事：
1. ``ensure_default_plans()`` 首次启动时把 4 档套餐写进库（按 code 幂等）；
2. ``snapshot()`` 给出「当前套餐 / 本月已发 / 额度 / 剩余」，接口和工作台共用；
3. ``consume_send()`` / ``bump_sent()`` 负责发送计费，**只算发送**，收到不扣额度。

并发口径：扣额度用 ``UPDATE ... WHERE sent + n <= allowance RETURNING`` 一条 SQL 完成，
不做「先查后写」——和消息配额那次踩过的坑一样，并发事件下先查后写会超发。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plan import Plan, Subscription, UsageMonth
from app.models.user import User

logger = logging.getLogger(__name__)

__all__ = [
    "Plan",
    "Subscription",
    "UsageMonth",
    "allowance_of",
    "bump_received",
    "consume_send",
    "ensure_default_plans",
    "extend_from",
    "month_key",
    "snapshot",
]

#: 内置套餐：价格与额度按「发信量」定价，年付 = 10 个月
DEFAULT_PLANS: list[dict] = [
    {
        "code": "free",
        "name": "免费版",
        "tagline": "先把机器人跑起来",
        "price_month": 0.0,
        "price_year": 0.0,
        "monthly_sent_quota": 500,
        "bot_limit": 1,
        "plugin_limit": 3,
        "highlight": False,
        "sort_order": 10,
        "features": [
            "每月 500 条发送额度",
            "1 个机器人 · 3 个插件",
            "快捷回复 / 自定义 API / WebSocket",
            "社区支持",
        ],
    },
    {
        "code": "basic",
        "name": "基础版",
        "tagline": "个人开发者与小群运营",
        "price_month": 29.0,
        "price_year": 290.0,
        "monthly_sent_quota": 10000,
        "bot_limit": 3,
        "plugin_limit": 10,
        "highlight": False,
        "sort_order": 20,
        "features": [
            "每月 10,000 条发送额度",
            "3 个机器人 · 10 个插件",
            "消息预设 / 定时消息 / 发送日志",
            "邮件工单支持",
        ],
    },
    {
        "code": "pro",
        "name": "专业版",
        "tagline": "多机器人批量运营",
        "price_month": 89.0,
        "price_year": 890.0,
        "monthly_sent_quota": 50000,
        "bot_limit": 10,
        "plugin_limit": 0,
        "highlight": True,
        "sort_order": 30,
        "features": [
            "每月 50,000 条发送额度",
            "10 个机器人 · 插件不限",
            "全量事件订阅 + 在线函数",
            "优先邮件支持",
        ],
    },
    {
        "code": "enterprise",
        "name": "旗舰版",
        "tagline": "机构与高并发业务",
        "price_month": 299.0,
        "price_year": 2990.0,
        "monthly_sent_quota": 300000,
        "bot_limit": 0,
        "plugin_limit": 0,
        "highlight": False,
        "sort_order": 40,
        "features": [
            "每月 300,000 条发送额度",
            "机器人数量不限",
            "自定义配额与专属通道",
            "专属技术支持",
        ],
    },
]

FREE_CODE = "free"


def month_key(when: datetime | None = None) -> str:
    return (when or datetime.utcnow()).strftime("%Y-%m")


async def ensure_default_plans(session: AsyncSession) -> int:
    """把内置套餐写进库；已存在（按 code）就不动，返回新增条数。"""
    added = 0
    for item in DEFAULT_PLANS:
        exists = (
            await session.execute(select(Plan.id).where(Plan.code == item["code"]))
        ).scalar_one_or_none()
        if exists:
            continue
        session.add(
            Plan(
                code=item["code"],
                name=item["name"],
                tagline=item["tagline"],
                price_month=item["price_month"],
                price_year=item["price_year"],
                monthly_sent_quota=item["monthly_sent_quota"],
                bot_limit=item["bot_limit"],
                plugin_limit=item["plugin_limit"],
                features_json=json.dumps(item["features"], ensure_ascii=False),
                highlight=item["highlight"],
                enabled=True,
                sort_order=item["sort_order"],
            )
        )
        added += 1
    if added:
        await session.commit()
        logger.info("已写入 %s 档内置套餐", added)
    return added


async def active_subscription(session: AsyncSession, user_id: int) -> Subscription | None:
    """当前有效的订阅（取 end_at 最大的那条）。"""
    now = datetime.utcnow()
    return (
        await session.execute(
            select(Subscription)
            .where(
                Subscription.user_id == user_id,
                Subscription.status == "active",
                Subscription.end_at > now,
            )
            .order_by(Subscription.end_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def plan_of(session: AsyncSession, user_id: int) -> tuple[Plan | None, Subscription | None]:
    sub = await active_subscription(session, user_id)
    if sub is None:
        return None, None
    plan = await session.get(Plan, sub.plan_id)
    return plan, sub


async def free_plan(session: AsyncSession) -> Plan | None:
    return (
        await session.execute(select(Plan).where(Plan.code == FREE_CODE))
    ).scalar_one_or_none()


async def allowance_of(session: AsyncSession, user_id: int) -> tuple[int, str]:
    """本月可用发送额度与套餐名；没订阅就按免费版算。"""
    plan, _sub = await plan_of(session, user_id)
    if plan is None:
        plan = await free_plan(session)
    if plan is None:
        return 0, "免费版"
    return int(plan.monthly_sent_quota or 0), plan.name


async def usage_row(session: AsyncSession, user_id: int, month: str | None = None) -> UsageMonth | None:
    return (
        await session.execute(
            select(UsageMonth).where(
                UsageMonth.user_id == user_id,
                UsageMonth.month == (month or month_key()),
            )
        )
    ).scalar_one_or_none()


async def bump_received(session: AsyncSession, user_id: int) -> None:
    """收到不计费，只做统计（工作台要用）。"""
    month = month_key()
    stmt = pg_insert(UsageMonth).values(user_id=user_id, month=month, sent=0, received=1)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_usage_user_month",
        set_={"received": UsageMonth.received + 1},
    )
    await session.execute(stmt)


async def consume_send(session: AsyncSession, user_id: int, allowance: int, count: int = 1) -> tuple[bool, int]:
    """原子扣发送额度。返回 ``(是否允许, 扣完后的本月已发)``。

    allowance<=0 视为不限，只累加不拦。
    """
    month = month_key()
    await session.execute(
        pg_insert(UsageMonth)
        .values(user_id=user_id, month=month, sent=0, received=0)
        .on_conflict_do_nothing(constraint="uq_usage_user_month")
    )

    if allowance <= 0:
        await session.execute(
            text(
                "UPDATE usage_months SET sent = sent + :n, updated_at = now() "
                "WHERE user_id = :uid AND month = :m"
            ),
            {"n": count, "uid": user_id, "m": month},
        )
        row = await usage_row(session, user_id, month)
        return True, int(row.sent or 0) if row else count

    result = await session.execute(
        text(
            "UPDATE usage_months SET sent = sent + :n, updated_at = now() "
            "WHERE user_id = :uid AND month = :m AND sent + :n <= :allowance "
            "RETURNING sent"
        ),
        {"n": count, "uid": user_id, "m": month, "allowance": allowance},
    )
    row = result.first()
    if row is None:
        cur = await usage_row(session, user_id, month)
        return False, int(cur.sent or 0) if cur else 0
    return True, int(row[0])


def extend_from(current_end: datetime | None, period: str) -> tuple[datetime, datetime]:
    """续费从「当前到期时间」往后接，过期了就从现在起算。"""
    now = datetime.utcnow()
    start = current_end if (current_end and current_end > now) else now
    days = 365 if period == "year" else 30
    return start, start + timedelta(days=days)


async def snapshot(session: AsyncSession, user: User) -> dict:
    """购买页 / 工作台要的口径，一处算好。"""
    plan, sub = await plan_of(session, user.id)
    allowance, plan_name = await allowance_of(session, user.id)
    used_row = await usage_row(session, user.id)
    used = int(used_row.sent or 0) if used_row else 0
    received = int(used_row.received or 0) if used_row else 0
    return {
        "plan": None
        if plan is None
        else {
            "id": plan.id,
            "code": plan.code,
            "name": plan.name,
            "monthly_sent_quota": int(plan.monthly_sent_quota or 0),
            "bot_limit": int(plan.bot_limit or 0),
            "plugin_limit": int(plan.plugin_limit or 0),
        },
        "plan_name": plan_name,
        "expires_at": sub.end_at if sub else None,
        "period": sub.period if sub else None,
        "month": month_key(),
        "sent": used,
        "received": received,
        "allowance": allowance,
        "remaining": max(0, allowance - used) if allowance > 0 else None,
    }
