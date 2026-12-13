"""自定义 API —— 出站通道。

外部系统拿平台签发的密钥，直接调这里发消息，不用碰 QQ 的 OAuth。

安全设计：
- 密钥明文只在创建时返回一次，库里只存 sha256 摘要 + 展示前缀；
- 每个请求都记日志（密钥、端点、状态码、IP）；
- scope 分 ``send``（发消息）与 ``read``（读机器人列表）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.crypto import decrypt_secret
from app.db.base import get_db
from app.models.bot import Bot
from app.models.openapi import OpenApiKey, OpenApiLog
from app.models.user import User
from app.schemas.openapi import (
    OpenApiKeyCreate,
    OpenApiKeyCreated,
    OpenApiKeyList,
    OpenApiKeyOut,
    OpenApiKeyUpdate,
    OpenApiLogOut,
    SendMessageIn,
)
from app.services.qq_api import QQApiError, QQBotApi

logger = logging.getLogger(__name__)
router = APIRouter()

VALID_SCOPES = {"send", "read"}


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _mask(key_prefix: str | None) -> str:
    if not key_prefix:
        return "sk-****"
    return f"{key_prefix}{'*' * 8}"


def _scopes_of(row: OpenApiKey) -> list[str]:
    try:
        value = json.loads(row.scopes or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def _to_out(row: OpenApiKey) -> OpenApiKeyOut:
    return OpenApiKeyOut(
        id=row.id,
        name=row.name,
        key_masked=_mask(row.key_prefix),
        scopes=_scopes_of(row),
        enabled=bool(row.is_active),
        call_count=row.call_count or 0,
        review_status=(row.review_status or "approved"),
        review_note=row.review_note,
        last_used_at=row.last_used_at,
        created_at=row.created_at,
    )


# ---------------------------------------------------------------- 密钥管理


@router.get("/keys", response_model=OpenApiKeyList)
async def list_keys(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    total = (
        await db.execute(
            select(func.count(OpenApiKey.id)).where(OpenApiKey.user_id == current_user.id)
        )
    ).scalar_one()
    rows = (
        await db.execute(
            select(OpenApiKey)
            .where(OpenApiKey.user_id == current_user.id)
            .order_by(OpenApiKey.id.desc())
        )
    ).scalars().all()
    return OpenApiKeyList(total=total, keys=[_to_out(r) for r in rows])


@router.post("/keys", response_model=OpenApiKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_key(
    payload: OpenApiKeyCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bad = [s for s in payload.scopes if s not in VALID_SCOPES]
    if bad:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"未知权限：{', '.join(bad)}；只支持 {', '.join(sorted(VALID_SCOPES))}",
        )

    raw = f"sk-{secrets.token_urlsafe(36)}"
    prefix = raw[:11]

    # 平台可以要求密钥先经管理员审核；默认不强制，保持开箱可用
    review_required = await _review_required(db)

    row = OpenApiKey(
        user_id=current_user.id,
        key=_digest(raw),
        key_prefix=prefix,
        name=payload.name,
        scopes=json.dumps(payload.scopes or ["send"], ensure_ascii=False),
        is_active=True,
        call_count=0,
        review_status="pending" if review_required else "approved",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)

    base = _to_out(row)
    return OpenApiKeyCreated(
        **base.model_dump(),
        key=raw,
    )


@router.patch("/keys/{key_id}", response_model=OpenApiKeyOut)
async def update_key(
    key_id: int,
    payload: OpenApiKeyUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(OpenApiKey, key_id)
    if row is None or row.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="密钥不存在")

    if payload.name is not None:
        row.name = payload.name
    if payload.enabled is not None:
        row.is_active = payload.enabled
    if payload.scopes is not None:
        bad = [s for s in payload.scopes if s not in VALID_SCOPES]
        if bad:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f"未知权限：{', '.join(bad)}"
            )
        row.scopes = json.dumps(payload.scopes, ensure_ascii=False)

    await db.commit()
    await db.refresh(row)
    return _to_out(row)


@router.delete("/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_key(
    key_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(OpenApiKey, key_id)
    if row is None or row.user_id != current_user.id:
        return
    await db.delete(row)
    await db.commit()


@router.get("/logs", response_model=list[OpenApiLogOut])
async def list_logs(
    key_id: int | None = None,
    skip: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    cond = [OpenApiLog.user_id == current_user.id]
    if key_id:
        cond.append(OpenApiLog.api_key_id == key_id)

    rows = (
        await db.execute(
            select(OpenApiLog)
            .where(*cond)
            .order_by(OpenApiLog.id.desc())
            .offset(skip)
            .limit(min(limit, 200))
        )
    ).scalars().all()

    out = []
    for row in rows:
        try:
            payload = json.loads(row.payload or "{}")
        except (TypeError, ValueError):
            payload = None
        out.append(
            OpenApiLogOut(
                id=row.id,
                key_id=row.api_key_id,
                endpoint=row.endpoint,
                method=row.method,
                status_code=row.status_code,
                payload=payload,
                ip_address=row.ip_address,
                created_at=row.created_at,
            )
        )
    return out


# ---------------------------------------------------------------- 对外调用


async def _auth_key(
    x_api_key: str = Header(..., alias="X-API-Key", description="平台签发的 sk- 密钥"),
    db: AsyncSession = Depends(get_db),
) -> OpenApiKey:
    row = (
        await db.execute(
            select(OpenApiKey).where(
                OpenApiKey.key == _digest(x_api_key), OpenApiKey.is_active.is_(True)
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="密钥无效或已停用")

    status_value = (row.review_status or "approved").lower()
    if status_value != "approved":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="密钥待审核或已被拒绝" if status_value == "pending" else "密钥审核未通过",
        )

    row.last_used_at = datetime.utcnow()
    row.call_count = (row.call_count or 0) + 1
    await db.commit()
    return row


def _need_scope(key: OpenApiKey, scope: str) -> None:
    if scope not in _scopes_of(key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=f"密钥缺少 {scope} 权限"
        )


async def _review_required(db: AsyncSession) -> bool:
    """平台是否要求密钥先经管理员审核。

    由系统配置 ``openapi_review_required`` 控制，默认关闭——
    保持开箱可用，需要合规管控时在管理后台打开即可。
    """
    from app.models.admin import SystemConfig

    row = (
        await db.execute(
            select(SystemConfig).where(SystemConfig.key == "openapi_review_required")
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    return (row.value or "").strip().strip('"').lower() in ("true", "1")


async def _log_call(    db: AsyncSession, key: OpenApiKey, request: Request, endpoint: str,
    payload: dict, status_code: int, response: dict | None = None,
) -> None:
    db.add(
        OpenApiLog(
            user_id=key.user_id,
            api_key_id=key.id,
            endpoint=endpoint,
            method=request.method,
            payload=json.dumps(payload, ensure_ascii=False)[:4000],
            response=json.dumps(response or {}, ensure_ascii=False)[:4000],
            status_code=status_code,
            ip_address=request.client.host if request.client else None,
            user_agent=(request.headers.get("user-agent") or "")[:500],
        )
    )
    await db.commit()


@router.get("/v1/bots")
async def external_list_bots(
    request: Request,
    key: OpenApiKey = Depends(_auth_key),
    db: AsyncSession = Depends(get_db),
):
    """外部系统读取自己的机器人列表。"""
    _need_scope(key, "read")
    bots = (
        await db.execute(select(Bot).where(Bot.user_id == key.user_id))
    ).scalars().all()

    data = [
        {
            "id": b.id,
            "appid": b.bot_appid,
            "name": b.bot_name,
            "transport": getattr(b, "transport", "webhook"),
            "ws_status": getattr(b, "ws_status", "offline"),
            "status": b.status.value if hasattr(b.status, "value") else str(b.status),
        }
        for b in bots
    ]
    await _log_call(db, key, request, "/v1/bots", {}, 200, {"count": len(data)})
    return {"code": 0, "data": data}


@router.post("/v1/send_message")
async def external_send_message(
    payload: SendMessageIn,
    request: Request,
    key: OpenApiKey = Depends(_auth_key),
    db: AsyncSession = Depends(get_db),
):
    """外部系统发消息。"""
    _need_scope(key, "send")

    bot = await db.get(Bot, payload.bot_id)
    if bot is None or bot.user_id != key.user_id:
        await _log_call(db, key, request, "/v1/send_message", payload.model_dump(), 404)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")

    api = QQBotApi(bot.bot_appid, decrypt_secret(bot.bot_secret))
    try:
        if payload.scene == "group":
            result = await api.send_group_message(
                payload.target,
                content=payload.content or None,
                markdown=payload.markdown,
                media=payload.media,
                card=payload.card,
                keyboard=payload.keyboard,
                msg_id=payload.msg_id,
                msg_seq=payload.msg_seq,
                event_id=payload.event_id,
            )
        elif payload.scene == "c2c":
            result = await api.send_c2c_message(
                payload.target,
                content=payload.content or None,
                markdown=payload.markdown,
                media=payload.media,
                card=payload.card,
                keyboard=payload.keyboard,
                msg_id=payload.msg_id,
                msg_seq=payload.msg_seq,
                event_id=payload.event_id,
                is_wakeup=payload.is_wakeup,
            )
        else:
            result = await api.send_channel_message(
                payload.target,
                content=payload.content or None,
                ark=None,
                msg_id=payload.msg_id,
            )
    except QQApiError as exc:
        await _log_call(
            db, key, request, "/v1/send_message", payload.model_dump(), 502,
            {"code": exc.code, "message": exc.message},
        )
        return {
            "code": exc.code,
            "message": exc.message,
            "trace_id": exc.trace_id,
        }

    bot.message_sent = (bot.message_sent or 0) + 1
    await db.commit()
    await _log_call(db, key, request, "/v1/send_message", payload.model_dump(), 200, result)
    return {"code": 0, "message": "ok", "data": result}
