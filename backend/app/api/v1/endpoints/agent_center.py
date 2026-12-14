"""代理中心 + 管理端代理列表（新）。

注意：同目录下的 ``agent.py`` 是早期草稿（同步 ORM、字段与模型对不上、**没有挂进路由**），
这里不碰它；新接口一律走本文件，挂载见 ``api/v1/__init__.py``。

分成口径见 ``services/agent.py``：只分平台自营商品（套餐 / 额度包 / AI 额度包），
钱直接进代理钱包（唯一真相），``agent_commissions`` 只作对账。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_admin
from app.core.config import settings
from app.db.base import get_db
from app.models.agent import AgentCommission
from app.models.billing import Order
from app.models.user import User
from app.services import agent as agent_service

logger = logging.getLogger(__name__)

router = APIRouter()
admin_router = APIRouter()


def _invite_url(code: str | None) -> str | None:
    if not code:
        return None
    base = (settings.PUBLIC_BASE_URL or "https://qqbot.sparkmaker.online").rstrip("/")
    return f"{base}/register?invite={code}"


@router.get("/me", summary="代理中心口径")
async def agent_me(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    data = await agent_service.snapshot(db, current_user)
    data["invite_url"] = _invite_url(data.get("invite_code"))
    return data


@router.post("/invite-code", summary="生成/查看我的邀请码")
async def create_invite_code(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """懒生成邀请码。普通用户也能生成，但只有代理的码在注册时才会被绑定。"""
    code = await agent_service.ensure_invite_code(db, current_user)
    await db.commit()
    return {"ok": True, "invite_code": code, "invite_url": _invite_url(code)}


@router.get("/commissions", summary="我的分成流水")
async def my_commissions(
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(AgentCommission, Order.order_no, Order.title, User.username)
            .join(Order, Order.id == AgentCommission.order_id)
            .join(User, User.id == AgentCommission.buyer_id)
            .where(AgentCommission.agent_id == current_user.id)
            .order_by(AgentCommission.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).all()
    return [
        {
            "order_no": row[1],
            "title": row[2],
            "buyer": row[3],
            "rate": float(row[0].rate or 0),
            "amount": round(float(row[0].amount or 0), 2),
            "created_at": row[0].created_at.isoformat() if row[0].created_at else None,
        }
        for row in rows
    ]


@admin_router.get("/agents", summary="代理列表（含统计）")
async def admin_agents(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    return {"items": await agent_service.list_agents(db)}
