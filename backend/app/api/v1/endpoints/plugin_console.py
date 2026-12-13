"""插件控制台：实时看插件输出、手动触发、重启、清空。

SSE 那条链路不能用 Authorization 头（浏览器的 EventSource 不支持自定义 header），
所以 ``/stream`` 额外接受 ``?token=`` 查询参数，用同一套 JWT 校验。
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.db.base import AsyncSessionLocal, get_db
from app.models.bot import Bot
from app.models.plugin import Plugin, PluginInstall
from app.models.user import User
from app.services.plugin_logs import log_buffer
from app.services.plugin_runtime import (
    get_instance,
    load_manifest,
    plugin_root,
    reset_instance,
)

logger = logging.getLogger(__name__)
router = APIRouter()

HEARTBEAT_SECONDS = 15


async def _owned_install(install_id: int, user: User, db: AsyncSession) -> tuple[PluginInstall, Plugin]:
    row = await db.get(PluginInstall, install_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未安装该插件")
    bot = (
        await db.execute(select(Bot).where(Bot.id == row.bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    plugin = await db.get(Plugin, row.plugin_id)
    if plugin is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="插件已被删除")
    return row, plugin


async def _user_from_token(token: str) -> User:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id = int(payload.get("sub"))
    except (JWTError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="令牌无效")

    async with AsyncSessionLocal() as session:
        user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="用户不存在")
    return user


@router.get("/{install_id}/logs")
async def get_logs(
    install_id: int,
    limit: int = Query(200, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_install(install_id, current_user, db)
    return {
        "install_id": install_id,
        "items": log_buffer.snapshot(install_id, limit),
        "stats": log_buffer.stats(),
    }


@router.delete("/{install_id}/logs", status_code=status.HTTP_204_NO_CONTENT)
async def clear_logs(
    install_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_install(install_id, current_user, db)
    log_buffer.clear(install_id)


@router.post("/{install_id}/restart")
async def restart_runtime(
    install_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, plugin = await _owned_install(install_id, current_user, db)
    stopped = await reset_instance(install_id)
    log_buffer.append(
        install_id,
        "info",
        f"手动重启（原实例{'已停止' if stopped else '本就不存在'}）",
        "system",
    )
    return {"ok": True, "stopped": stopped, "plugin": plugin.name}


@router.post("/{install_id}/test")
async def test_call(
    install_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动发一条测试消息进插件，返回插件的回复。"""
    install, plugin = await _owned_install(install_id, current_user, db)
    bot = await db.get(Bot, install.bot_id)

    slug = getattr(plugin, "slug", None) or f"plugin-{plugin.id}"
    plugin_dir = plugin_root() / slug
    try:
        manifest = load_manifest(plugin_dir)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        log_buffer.append(install_id, "error", f"manifest 读取失败：{exc}", "system")
        raise HTTPException(status_code=400, detail=f"插件目录异常：{exc}")

    try:
        config = json.loads(install.config_json or "{}")
    except (TypeError, ValueError):
        config = {}

    payload = {
        "id": str(uuid.uuid4()),
        "type": "message",
        "bot": {
            "appid": bot.bot_appid if bot else None,
            "name": bot.bot_name if bot else None,
            "id": bot.id if bot else None,
        },
        "config": config,
        "event": {
            "type": "message",
            "scene": "group",
            "event_type": "TEST",
            "content": "/test 来自控制台的测试消息",
            "msg_id": "TEST_MSG_ID",
            "group_openid": "TEST_GROUP",
            "author": "控制台",
        },
    }

    started = datetime.utcnow()
    instance = await get_instance(install_id, manifest, plugin_dir)
    raw = await instance.call(payload)
    elapsed = int((datetime.utcnow() - started).total_seconds() * 1000)

    return {"ok": True, "reply": raw, "latency_ms": elapsed, "plugin": plugin.name}


@router.get("/{install_id}/stream")
async def stream_logs(
    install_id: int,
    request: Request,
    token: str = Query(..., description="EventSource 不支持自定义 header，所以用查询参数传 JWT"),
    db: AsyncSession = Depends(get_db),
):
    user = await _user_from_token(token)
    await _owned_install(install_id, user, db)

    queue = log_buffer.subscribe(install_id)

    async def event_source():
        try:
            # 先补发最近 100 条，避免打开就是空白
            for item in log_buffer.snapshot(install_id, 100):
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    # 心跳：注释行不会触发前端 onmessage
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            log_buffer.unsubscribe(install_id, queue)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
