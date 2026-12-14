"""代理分发：邀请码、上下级绑定、订单分成、代理中心口径。

三条规则（用户口径「做好代理分发体系」）：

1. **谁能分销**：``agent_levels`` 里的等级 + 有效期无限制；用户 ``role=agent``
   或挂了 ``agent_level_id`` 就算代理。
2. **怎么绑定**：代理有唯一 ``invite_code``，新用户注册时带上它 → ``users.agent_id`` 指向该代理。
   无效码**静默忽略**（注册不应因为一个错码失败）。
3. **怎么分钱**：被邀请用户买**平台自营商品**（套餐 / 额度包 / AI 额度包）并交付成功后，
   按代理等级的 ``commission_rate`` 给代理钱包加钱，并写一条 ``agent_commissions``。
   幂等键是 ``order_id``（网关会重推回调、管理员可能点两次确认）。

为什么钱进钱包而不是单独一本「佣金账」：钱包是唯一真相（``users.balance``），
代理要能直接拿它续费/买额度包；单独记账会造成两处余额打架。
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.wallet import credit
from app.models.agent import AgentCommission, AgentLevel
from app.models.billing import LedgerKind, Order, OrderKind, OrderStatus
from app.models.user import User, UserRole

logger = logging.getLogger(__name__)

__all__ = [
    "COMMISSION_KINDS",
    "bind_invite",
    "ensure_invite_code",
    "find_agent_by_code",
    "list_agents",
    "pay_commission",
    "snapshot",
]

#: 参与分成的平台自营商品。充值（钱进来）、插件（作者已有分成）、
#: 试用、代理升级自身都不参与——代理升级是买「分销资格」，再返点就成了刷等级。
COMMISSION_KINDS = (
    OrderKind.PLAN.value,
    OrderKind.QUOTA_PACKAGE.value,
    OrderKind.AI_PACK.value,
)

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 去掉 0/O/1/I 这类易混字符
INVITE_CODE_LEN = 8


def generate_invite_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(INVITE_CODE_LEN))


async def ensure_invite_code(session: AsyncSession, user: User) -> str:
    """拿到（必要时生成）自己的邀请码。唯一冲突就重试几次。"""
    if user.invite_code:
        return user.invite_code

    for _ in range(6):
        code = generate_invite_code()
        exists = (
            await session.execute(select(User.id).where(User.invite_code == code))
        ).scalar_one_or_none()
        if exists:
            continue
        user.invite_code = code
        await session.flush()
        return code

    raise RuntimeError("邀请码生成失败（连续冲突），请稍后重试")


async def find_agent_by_code(session: AsyncSession, code: str | None) -> User | None:
    """按邀请码找代理。只认「真代理」：有等级或有 agent 角色。"""
    code = (code or "").strip().upper()
    if not code:
        return None
    user = (
        await session.execute(select(User).where(User.invite_code == code))
    ).scalar_one_or_none()
    if user is None:
        return None
    if user.role != UserRole.AGENT and user.agent_level_id is None:
        # 普通用户也可能被动生成过邀请码（例如进过代理中心），不给他分销资格
        return None
    return user


async def bind_invite(session: AsyncSession, user: User, code: str | None) -> User | None:
    """注册时绑定上级代理。无效码 / 自己邀请自己都静默忽略。"""
    agent = await find_agent_by_code(session, code)
    if agent is None or agent.id == user.id:
        return None
    user.agent_id = agent.id
    return agent


async def _rate_of(session: AsyncSession, agent: User) -> tuple[float, int | None]:
    if not agent.agent_level_id:
        return 0.0, None
    level = await session.get(AgentLevel, agent.agent_level_id)
    if level is None or not level.enabled:
        return 0.0, None
    return max(0.0, min(1.0, float(level.commission_rate or 0.0))), level.id


async def pay_commission(session: AsyncSession, order: Order) -> float:
    """订单交付后给上级代理分成。返回分成金额（0 = 没分）。

    幂等：``agent_commissions.order_id`` 唯一，重复调用直接返回 0。
    只在 ``order.kind`` 属于 ``COMMISSION_KINDS`` 且实付 > 0 时才分。
    """
    if order.kind not in COMMISSION_KINDS:
        return 0.0
    amount_paid = round(float(order.final_amount or 0), 2)
    if amount_paid <= 0:
        return 0.0

    exists = (
        await session.execute(
            select(AgentCommission.id).where(AgentCommission.order_id == order.id)
        )
    ).scalar_one_or_none()
    if exists:
        return 0.0

    buyer = await session.get(User, order.user_id)
    if buyer is None or not buyer.agent_id:
        return 0.0
    agent = await session.get(User, buyer.agent_id)
    if agent is None or agent.id == buyer.id:
        return 0.0

    rate, level_id = await _rate_of(session, agent)
    if rate <= 0:
        return 0.0
    amount = round(amount_paid * rate, 2)
    if amount <= 0:
        return 0.0

    session.add(
        AgentCommission(
            order_id=order.id,
            agent_id=agent.id,
            buyer_id=buyer.id,
            level_id=level_id,
            rate=rate,
            amount=amount,
        )
    )
    # 钱进代理钱包（唯一真相），流水里留一条 commission 方便对账
    await credit(
        session,
        agent,
        amount,
        kind=LedgerKind.COMMISSION,
        description=f"代理分成 {int(rate * 100)}%：{order.title}（{order.order_no}）",
        order_id=order.id,
    )
    # 订单备注追加一句，客服对账时不用再翻两张表
    note = (order.note or "").strip()
    tail = f"代理分成 {amount:.2f} 元（{int(rate * 100)}%）"
    order.note = (f"{note}；{tail}" if note else tail)[:300]
    logger.info(
        "代理分成：order=%s agent=%s rate=%s amount=%s",
        order.order_no,
        agent.id,
        rate,
        amount,
    )
    return amount


async def snapshot(session: AsyncSession, user: User) -> dict:
    """代理中心要的口径：等级、邀请码、邀请人数、成交额、累计佣金、最近分成。"""
    level = await session.get(AgentLevel, user.agent_level_id) if user.agent_level_id else None

    invitees = int(
        (
            await session.execute(
                select(func.count(User.id)).where(User.agent_id == user.id)
            )
        ).scalar_one()
        or 0
    )

    # 被邀请用户的付费订单（含未交付的？只算已经付钱/交付的，pending 不算成交）
    paid_states = (OrderStatus.PAID.value, OrderStatus.FULFILLED.value)
    sales = (
        await session.execute(
            select(
                func.count(Order.id),
                func.coalesce(func.sum(Order.final_amount), 0.0),
            )
            .join(User, User.id == Order.user_id)
            .where(User.agent_id == user.id, Order.status.in_(paid_states))
        )
    ).first()
    order_count, sales_total = int(sales[0] or 0), round(float(sales[1] or 0), 2)

    commission_total = round(
        float(
            (
                await session.execute(
                    select(func.coalesce(func.sum(AgentCommission.amount), 0.0)).where(
                        AgentCommission.agent_id == user.id
                    )
                )
            ).scalar_one()
            or 0
        ),
        2,
    )

    recent_rows = (
        await session.execute(
            select(AgentCommission, Order.order_no, User.username)
            .join(Order, Order.id == AgentCommission.order_id)
            .join(User, User.id == AgentCommission.buyer_id)
            .where(AgentCommission.agent_id == user.id)
            .order_by(AgentCommission.id.desc())
            .limit(10)
        )
    ).all()

    return {
        "is_agent": user.is_agent,
        "level": None
        if level is None
        else {
            "id": level.id,
            "name": level.name,
            "discount": float(level.discount or 1.0),
            "commission_rate": float(level.commission_rate or 0.0),
        },
        "invite_code": user.invite_code,
        "invitees": invitees,
        "orders": order_count,
        "sales_total": sales_total,
        "commission_total": commission_total,
        "balance": round(float(user.balance or 0), 2),
        "recent": [
            {
                "order_no": row[1],
                "buyer": row[2],
                "rate": float(row[0].rate or 0),
                "amount": round(float(row[0].amount or 0), 2),
                "title": None,
                "created_at": row[0].created_at.isoformat() if row[0].created_at else None,
            }
            for row in recent_rows
        ],
    }


async def list_agents(session: AsyncSession) -> list[dict]:
    """管理端：代理列表 + 每人统计（邀请数 / 成交订单 / 成交额 / 佣金）。

    统计口径与 ``snapshot()`` 完全一致（同一批 paid/fulfilled 订单），
    否则管理端看到的成交额和代理自己看到的对不上。
    """
    agents = (
        await session.execute(
            select(User).where(
                (User.role == UserRole.AGENT) | (User.agent_level_id.isnot(None))
            ).order_by(User.id.asc())
        )
    ).scalars().all()
    if not agents:
        return []

    agent_ids = [a.id for a in agents]
    paid_states = (OrderStatus.PAID.value, OrderStatus.FULFILLED.value)

    # 邀请人数
    invite_rows = (
        await session.execute(
            select(User.agent_id, func.count(User.id))
            .where(User.agent_id.in_(agent_ids))
            .group_by(User.agent_id)
        )
    ).all()
    invitees = {int(r[0]): int(r[1]) for r in invite_rows}

    # 成交订单数与成交额（按买家所属代理分组）
    sales_rows = (
        await session.execute(
            select(
                User.agent_id,
                func.count(Order.id),
                func.coalesce(func.sum(Order.final_amount), 0.0),
            )
            .join(Order, Order.user_id == User.id)
            .where(User.agent_id.in_(agent_ids), Order.status.in_(paid_states))
            .group_by(User.agent_id)
        )
    ).all()
    sales = {int(r[0]): (int(r[1]), round(float(r[2] or 0), 2)) for r in sales_rows}

    # 佣金合计
    commission_rows = (
        await session.execute(
            select(AgentCommission.agent_id, func.coalesce(func.sum(AgentCommission.amount), 0.0))
            .where(AgentCommission.agent_id.in_(agent_ids))
            .group_by(AgentCommission.agent_id)
        )
    ).all()
    commissions = {int(r[0]): round(float(r[1] or 0), 2) for r in commission_rows}

    # 等级名（一次查完）
    level_ids = [a.agent_level_id for a in agents if a.agent_level_id]
    levels: dict[int, AgentLevel] = {}
    if level_ids:
        for level in (
            await session.execute(select(AgentLevel).where(AgentLevel.id.in_(level_ids)))
        ).scalars().all():
            levels[level.id] = level

    out: list[dict] = []
    for agent in agents:
        level = levels.get(agent.agent_level_id) if agent.agent_level_id else None
        order_count, sales_total = sales.get(agent.id, (0, 0.0))
        out.append(
            {
                "id": agent.id,
                "username": agent.username,
                "email": agent.email or "",
                "level": None if level is None else {"id": level.id, "name": level.name},
                "invite_code": agent.invite_code,
                "invitees": invitees.get(agent.id, 0),
                "orders": order_count,
                "sales_total": sales_total,
                "commission_total": commissions.get(agent.id, 0.0),
                "balance": round(float(agent.balance or 0), 2),
                "created_at": agent.created_at.isoformat() if agent.created_at else None,
            }
        )
    return out
