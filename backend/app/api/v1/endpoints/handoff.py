"""机器人 AI 人工接管配置：飞书机器人 / 邮件通知。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.crypto import encrypt_secret
from app.db.base import get_db
from app.models.ai_chat import AIHandoffConfig
from app.models.bot import Bot
from app.models.user import User
from app.schemas.ai_chat import AIHandoffUpdateIn
from app.services import ai_handoff

router = APIRouter()


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(
            select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id)
        )
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在或不属于你")
    return bot


@router.get("/bots/{bot_id}/ai/handoff", summary="人工接管与通知配置（不回显密钥）")
async def get_handoff_config(
    bot_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, user, db)
    cfg = await ai_handoff.load_config(db, bot_id)
    return ai_handoff.status_payload(cfg)


@router.put("/bots/{bot_id}/ai/handoff", summary="保存人工接管与通知配置")
async def save_handoff_config(
    bot_id: int,
    payload: AIHandoffUpdateIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, user, db)
    cfg = await ai_handoff.load_config(db, bot_id)

    try:
        if payload.clear_feishu_webhook:
            new_hook = ""
        elif payload.feishu_webhook is not None:
            raw_hook = payload.feishu_webhook.strip()
            if raw_hook:
                new_hook = encrypt_secret(ai_handoff.normalize_webhook(raw_hook))
            else:
                new_hook = ""
        else:
            new_hook = cfg.feishu_webhook_encrypted if cfg is not None else ""

        if payload.clear_feishu_secret:
            new_secret = ""
        elif payload.feishu_secret is not None:
            raw_secret = payload.feishu_secret.strip()
            if len(raw_secret) > 256:
                raise ValueError("飞书签名密钥过长（最多 256 字符）")
            new_secret = encrypt_secret(raw_secret) if raw_secret else ""
        else:
            new_secret = cfg.feishu_secret_encrypted if cfg is not None else ""

        emails = ai_handoff.parse_emails(payload.emails)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    raw_keywords = (payload.keywords or "").strip()
    if len(raw_keywords) > 1000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="人工接管关键词最多 1000 字")
    enabled = bool(payload.enabled)
    if enabled and not new_hook and not emails:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="开启人工接管前，请至少配置一个飞书机器人 webhook 或通知邮箱",
        )
    if cfg is None:
        cfg = AIHandoffConfig(bot_id=bot_id)
        db.add(cfg)
    cfg.feishu_webhook_encrypted = new_hook
    cfg.feishu_secret_encrypted = new_secret
    cfg.emails = ", ".join(emails)
    cfg.keywords = raw_keywords
    cfg.ai_detect_enabled = bool(payload.ai_detect_enabled)
    cfg.reply_text = (
        (payload.reply_text or "").strip()[:500] or ai_handoff.DEFAULT_REPLY_TEXT
    )
    cfg.enabled = enabled
    await db.commit()
    await db.refresh(cfg)
    return ai_handoff.status_payload(cfg)


@router.post("/bots/{bot_id}/ai/handoff/test", summary="发送人工接管测试通知")
async def test_handoff_notification(
    bot_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, user, db)
    cfg = await ai_handoff.load_config(db, bot_id)
    if cfg is None or not ai_handoff.config_has_channel(cfg):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请先配置并保存飞书机器人 webhook 或通知邮箱，再发送测试通知",
        )
    payload = await ai_handoff.build_test_payload(bot, cfg)
    results = await ai_handoff.deliver_notification(payload)
    ok = bool(results) and all(bool(r.get("ok")) for r in results)
    return {"ok": ok, "results": results}
