"""风控与运维：用户封禁 / API 密钥审核 / API 调试。

三项都在管理后台，权限分别是 ``users.write`` / ``openapi.review`` / ``bots.write``。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.core.audit import record_audit
from app.core.crypto import decrypt_secret
from app.core.permissions import has_scope
from app.db.base import get_db
from app.models.bot import Bot
from app.models.openapi import OpenApiKey
from app.models.user import User
from app.schemas.admin import AdminUserOut
from app.services.qq_api import QQApiError, QQBotApi

logger = logging.getLogger(__name__)
router = APIRouter()


async def _require(db: AsyncSession, user: User, scope: str) -> None:
    if not await has_scope(db, user, scope):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"缺少 {scope} 权限，请联系超级管理员分配",
        )


# ---------------------------------------------------------------- 用户封禁


class BanIn(BaseModel):
    reason: str = Field(..., min_length=1, max_length=200, description="封禁原因，用户登录时会看到")
    days: int = Field(0, ge=0, le=3650, description="0 表示永久")


class BanOut(BaseModel):
    ok: bool
    user_id: int
    is_active: bool
    ban_reason: str | None = None
    ban_until: datetime | None = None


@router.post("/users/{user_id}/ban", response_model=BanOut)
async def ban_user(
    user_id: int,
    payload: BanIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "users.write")
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="不能封禁自己")

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    user.is_active = False
    user.ban_reason = payload.reason
    user.banned_at = datetime.utcnow()
    user.banned_by = current_user.id
    user.ban_until = datetime.utcnow() + timedelta(days=payload.days) if payload.days else None

    await record_audit(
        db,
        user=current_user,
        action="user.ban",
        target=f"user:{user_id}",
        detail={"username": user.username, "reason": payload.reason, "days": payload.days},
    )
    await db.commit()
    await db.refresh(user)

    return BanOut(
        ok=True,
        user_id=user.id,
        is_active=bool(user.is_active),
        ban_reason=user.ban_reason,
        ban_until=user.ban_until,
    )


@router.post("/users/{user_id}/unban", response_model=BanOut)
async def unban_user(
    user_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "users.write")

    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    user.is_active = True
    user.ban_reason = None
    user.ban_until = None
    user.banned_at = None
    user.banned_by = None

    await record_audit(
        db, user=current_user, action="user.unban", target=f"user:{user_id}",
        detail={"username": user.username},
    )
    await db.commit()
    await db.refresh(user)

    return BanOut(ok=True, user_id=user.id, is_active=True)


# ---------------------------------------------------------------- API 密钥审核


class ApiKeyReviewOut(BaseModel):
    id: int
    user_id: int
    username: str | None = None
    name: str
    key_masked: str = ""
    scopes: list[str] = Field(default_factory=list)
    enabled: bool = True
    review_status: str = "approved"
    review_note: str | None = None
    call_count: int = 0
    created_at: datetime


class ReviewIn(BaseModel):
    note: str = Field("", max_length=200)


def _mask(prefix: str | None) -> str:
    return f"{prefix}{'*' * 8}" if prefix else "sk-****"


@router.get("/api-keys", response_model=list[ApiKeyReviewOut])
async def list_api_keys(
    review_status: str | None = Query(None, alias="status", pattern="^(pending|approved|rejected)$"),
    limit: int = Query(100, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "openapi.review")

    cond = []
    if review_status:
        cond.append(OpenApiKey.review_status == review_status)

    rows = (
        await db.execute(
            select(OpenApiKey, User.username)
            .join(User, User.id == OpenApiKey.user_id, isouter=True)
            .where(*cond)
            .order_by(OpenApiKey.id.desc())
            .limit(limit)
        )
    ).all()

    out = []
    for key, username in rows:
        try:
            scopes = __import__("json").loads(key.scopes or "[]")
        except (TypeError, ValueError):
            scopes = []
        out.append(
            ApiKeyReviewOut(
                id=key.id,
                user_id=key.user_id,
                username=username,
                name=key.name,
                key_masked=_mask(key.key_prefix),
                scopes=scopes if isinstance(scopes, list) else [],
                enabled=bool(key.is_active),
                review_status=key.review_status or "approved",
                review_note=key.review_note,
                call_count=key.call_count or 0,
                created_at=key.created_at,
            )
        )
    return out


async def _review(
    db: AsyncSession, current_user: User, key_id: int, *, approve: bool, note: str
) -> ApiKeyReviewOut:
    key = await db.get(OpenApiKey, key_id)
    if key is None:
        raise HTTPException(status_code=404, detail="密钥不存在")

    key.review_status = "approved" if approve else "rejected"
    key.review_note = note or None
    key.reviewed_by = current_user.id
    key.reviewed_at = datetime.utcnow()

    username = (
        await db.execute(select(User.username).where(User.id == key.user_id))
    ).scalar_one_or_none()

    await record_audit(
        db,
        user=current_user,
        action="openapi.approve" if approve else "openapi.reject",
        target=f"apikey:{key_id}",
        detail={"name": key.name, "owner": username, "note": note},
    )
    await db.commit()
    await db.refresh(key)

    return ApiKeyReviewOut(
        id=key.id,
        user_id=key.user_id,
        username=username,
        name=key.name,
        key_masked=_mask(key.key_prefix),
        scopes=__import__("json").loads(key.scopes or "[]"),
        enabled=bool(key.is_active),
        review_status=key.review_status,
        review_note=key.review_note,
        call_count=key.call_count or 0,
        created_at=key.created_at,
    )


@router.post("/api-keys/{key_id}/approve", response_model=ApiKeyReviewOut)
async def approve_api_key(
    key_id: int,
    payload: ReviewIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "openapi.review")
    return await _review(db, current_user, key_id, approve=True, note=payload.note)


@router.post("/api-keys/{key_id}/reject", response_model=ApiKeyReviewOut)
async def reject_api_key(
    key_id: int,
    payload: ReviewIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require(db, current_user, "openapi.review")
    return await _review(db, current_user, key_id, approve=False, note=payload.note)


# ---------------------------------------------------------------- API 调试


class DebugIn(BaseModel):
    bot_id: int
    scene: str = Field("group", pattern="^(group|c2c|channel)$")
    target: str = Field(..., min_length=1, description="group_openid / user_openid / channel_id")
    content: str = Field("", max_length=4000)
    kind: str = Field("text", pattern="^(text|markdown)$")
    msg_id: str | None = Field(None, description="带上就是被动回复")


class DebugOut(BaseModel):
    ok: bool
    latency_ms: int = 0
    qq_msg_id: str | None = None
    error_code: int | None = None
    error: str | None = None
    raw: dict | None = None


@router.post("/api-debug", response_model=DebugOut)
async def api_debug(
    payload: DebugIn,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """管理员代任意机器人发一条消息，看 QQ 侧真实返回。

    排查「用户说机器人不回」时最直接：拿真实 group_openid 发一次，
    要么成功拿到 msg_id，要么拿到具体错误码。
    """
    await _require(db, current_user, "bots.write")

    bot = await db.get(Bot, payload.bot_id)
    if bot is None:
        raise HTTPException(status_code=404, detail="机器人不存在")

    api = QQBotApi(bot.bot_appid, decrypt_secret(bot.bot_secret))
    started = datetime.utcnow()

    try:
        if payload.scene == "group":
            result = await api.send_group_message(
                payload.target,
                content=payload.content or None,
                markdown={"content": payload.content} if payload.kind == "markdown" else None,
                msg_id=payload.msg_id,
            )
        elif payload.scene == "c2c":
            result = await api.send_c2c_message(
                payload.target,
                content=payload.content or None,
                markdown={"content": payload.content} if payload.kind == "markdown" else None,
                msg_id=payload.msg_id,
            )
        else:
            result = await api.send_channel_message(
                payload.target, content=payload.content or None, msg_id=payload.msg_id
            )
    except QQApiError as exc:
        elapsed = int((datetime.utcnow() - started).total_seconds() * 1000)
        return DebugOut(
            ok=False,
            latency_ms=elapsed,
            error_code=exc.code,
            error=exc.message,
        )
    except Exception as exc:  # noqa: BLE001
        elapsed = int((datetime.utcnow() - started).total_seconds() * 1000)
        return DebugOut(ok=False, latency_ms=elapsed, error=str(exc)[:300])

    elapsed = int((datetime.utcnow() - started).total_seconds() * 1000)
    return DebugOut(
        ok=True,
        latency_ms=elapsed,
        qq_msg_id=(result or {}).get("id"),
        raw=result if isinstance(result, dict) else None,
    )
