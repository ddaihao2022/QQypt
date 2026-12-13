"""钱包：余额变动的唯一入口。

所有加减钱都必须走这里，保证「改余额」与「写流水」原子成对——
否则出现「钱扣了没流水」或「有流水余额没变」，对账就废了。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.billing import Ledger, LedgerKind
from app.models.user import User

logger = logging.getLogger(__name__)


class InsufficientBalance(Exception):
    def __init__(self, required: float, current: float):
        self.required = required
        self.current = current
        super().__init__(f"余额不足：需要 {required:.2f}，当前 {current:.2f}")


async def balance_of(session: AsyncSession, user_id: int) -> float:
    value = (
        await session.execute(select(User.balance).where(User.id == user_id))
    ).scalar_one_or_none()
    return round(float(value or 0.0), 2)


async def change_balance(
    session: AsyncSession,
    user: User,
    delta: float,
    *,
    kind: str | LedgerKind,
    description: str = "",
    order_id: int | None = None,
    allow_negative: bool = False,
) -> Ledger:
    """改余额并写一条流水。调用方负责 commit。"""
    delta = round(float(delta), 2)
    if delta == 0:
        raise ValueError("变动金额不能为 0")

    current = round(float(user.balance or 0.0), 2)
    after = round(current + delta, 2)

    if after < 0 and not allow_negative:
        raise InsufficientBalance(required=abs(delta), current=current)

    user.balance = after

    entry = Ledger(
        user_id=user.id,
        order_id=order_id,
        kind=kind.value if isinstance(kind, LedgerKind) else str(kind),
        amount=delta,
        balance_after=after,
        description=description[:300] or None,
    )
    session.add(entry)
    return entry


async def credit(session: AsyncSession, user: User, amount: float, **kwargs) -> Ledger:
    """入账（充值、分成、退款、调增）。"""
    if amount <= 0:
        raise ValueError("入账金额必须为正")
    return await change_balance(session, user, amount, **kwargs)


async def debit(session: AsyncSession, user: User, amount: float, **kwargs) -> Ledger:
    """出账（消费、购买）。余额不足抛 InsufficientBalance。"""
    if amount <= 0:
        raise ValueError("出账金额必须为正")
    return await change_balance(session, user, -amount, **kwargs)


def http_402(exc: InsufficientBalance) -> HTTPException:
    """把余额不足翻译成带提示的 HTTP 错误。"""
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"余额不足：需要 {exc.required:.2f} 元，当前 {exc.current:.2f} 元，请先充值",
    )


async def ledger_of(
    session: AsyncSession, user_id: int, *, skip: int = 0, limit: int = 50
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(Ledger)
            .where(Ledger.user_id == user_id)
            .order_by(Ledger.id.desc())
            .offset(skip)
            .limit(min(limit, 200))
        )
    ).scalars().all()
    return [
        {
            "id": r.id,
            "order_id": r.order_id,
            "kind": r.kind,
            "amount": round(r.amount, 2),
            "balance_after": round(r.balance_after, 2),
            "description": r.description,
            "created_at": r.created_at,
        }
        for r in rows
    ]
