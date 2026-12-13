"""审计相关的记录助手。

三个入口：
- ``record_login``   登录尝试（含失败原因）
- ``record_audit``   管理/敏感操作（写进已有的 GlobalLog）
- ``record_profile`` 机器人资料变更（只在真的变了才写，避免每次校验都刷一行）
"""
from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.admin import GlobalLog
from app.models.audit import BotProfileHistory, LoginLog
from app.models.bot import Bot, BotStatus
from app.models.user import User

logger = logging.getLogger(__name__)


def client_ip(request: Request | None) -> str | None:
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host[:64] if request.client else None


def user_agent(request: Request | None) -> str | None:
    if request is None:
        return None
    return (request.headers.get("user-agent") or "")[:300] or None


async def record_login(
    session: AsyncSession,
    *,
    username: str,
    success: bool,
    user_id: int | None = None,
    request: Request | None = None,
    reason: str | None = None,
) -> None:
    """写一条登录日志。由调用方负责 commit。"""
    session.add(
        LoginLog(
            user_id=user_id,
            username=username[:50],
            ip=client_ip(request),
            user_agent=user_agent(request),
            success=success,
            reason=(reason or "")[:120] or None,
        )
    )


async def record_audit(
    session: AsyncSession,
    *,
    user: User | None,
    action: str,
    target: str | None = None,
    detail: Any = None,
    request: Request | None = None,
) -> None:
    """写一条审计日志。``action`` 用 ``模块.动作`` 的形式，方便筛。"""
    if isinstance(detail, (dict, list)):
        detail_text = json.dumps(detail, ensure_ascii=False)[:4000]
    else:
        detail_text = (str(detail) if detail is not None else None)
        detail_text = detail_text[:4000] if detail_text else None

    session.add(
        GlobalLog(
            user_id=user.id if user else None,
            username=user.username if user else None,
            action=action[:100],
            target=(target or "")[:200] or None,
            detail=detail_text,
            ip_address=client_ip(request),
            user_agent=user_agent(request),
        )
    )


async def record_profile(
    session: AsyncSession,
    *,
    bot: Bot,
    source: str = "verify",
    changed_by: int | None = None,
    note: str | None = None,
) -> bool:
    """资料有变化才写一条快照。返回是否写入。"""
    last = None
    try:
        from sqlalchemy import select

        last = (
            await session.execute(
                select(BotProfileHistory)
                .where(BotProfileHistory.bot_id == bot.id)
                .order_by(BotProfileHistory.id.desc())
                .limit(1)
            )
        ).scalars().first()
    except Exception as exc:  # noqa: BLE001 - 历史表出问题不该影响主流程
        logger.warning("读取资料历史失败：%s", exc)
        return False

    current_status = bot.status.value if isinstance(bot.status, BotStatus) else str(bot.status or "")

    if last is not None and (
        last.name == bot.bot_name
        and last.avatar == bot.bot_avatar
        and last.appid == bot.bot_appid
        and last.status == current_status
    ):
        return False

    session.add(
        BotProfileHistory(
            bot_id=bot.id,
            name=bot.bot_name,
            avatar=bot.bot_avatar,
            appid=bot.bot_appid,
            status=current_status,
            source=source,
            changed_by=changed_by,
            note=note,
        )
    )
    return True
