"""在线函数：用户写 handle(ctx)，平台在隔离子进程里执行。

这是「自定义 API」三个通道里的第三个（前两个是出站密钥、入站转发）。
分发顺序：过滤 → 快捷回复 → 入站转发 → 插件 → 在线函数。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.base import get_db
from app.models.bot import Bot
from app.models.function import UserFunction
from app.models.user import User
from app.schemas.function import (
    FunctionCreate,
    FunctionOut,
    FunctionRunIn,
    FunctionRunOut,
    FunctionUpdate,
)
from app.services.code_sandbox import run_user_code

logger = logging.getLogger(__name__)
router = APIRouter()

#: 新函数的起始模板，界面直接预填
TEMPLATE = '''def handle(ctx):
    """ctx 里有：content / scene / author / event / config / bot

    返回：
      - 字符串        → 当成文本回复
      - dict          → {"kind": "text"|"markdown"|"card"|"ark"|"media", ...}
      - None          → 这条不处理，交给下一个环节
    """
    text = ctx.get("content", "")
    if "你好" in text:
        return "你好，我是机器人"
    return None
'''


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


def _to_out(row: UserFunction) -> FunctionOut:
    def _load(raw, default):
        try:
            value = json.loads(raw or "")
            return value if isinstance(value, dict) else default
        except (TypeError, ValueError):
            return default

    return FunctionOut(
        id=row.id,
        bot_id=row.bot_id,
        name=row.name,
        description=row.description,
        code=row.code,
        triggers=_load(row.triggers, {}),
        config=_load(row.config_json, {}),
        enabled=bool(row.enabled),
        priority=row.priority or 0,
        timeout_ms=row.timeout_ms or 5000,
        run_count=row.run_count or 0,
        last_error=row.last_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/template")
async def get_template(current_user: User = Depends(get_current_user)):
    """给前端预填用。"""
    return {
        "code": TEMPLATE,
        "ctx_fields": [
            "content 用户发来的文本",
            "scene group / c2c / channel",
            "author 发送者标识",
            "event 完整事件体",
            "config 你在后台配置的私有参数",
            "bot {appid, name, id}",
        ],
    }


@router.get("", response_model=list[FunctionOut])
async def list_functions(
    bot_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, current_user, db)
    rows = (
        await db.execute(
            select(UserFunction)
            .where(UserFunction.bot_id == bot_id)
            .order_by(UserFunction.priority.desc(), UserFunction.id.desc())
        )
    ).scalars().all()
    return [_to_out(r) for r in rows]


@router.post("", response_model=FunctionOut, status_code=status.HTTP_201_CREATED)
async def create_function(
    payload: FunctionCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(payload.bot_id, current_user, db)

    row = UserFunction(
        bot_id=payload.bot_id,
        name=payload.name,
        description=payload.description,
        code=payload.code,
        triggers=json.dumps(payload.triggers.model_dump(), ensure_ascii=False),
        config_json=json.dumps(payload.config, ensure_ascii=False),
        enabled=payload.enabled,
        priority=payload.priority,
        timeout_ms=payload.timeout_ms,
        run_count=0,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _to_out(row)


@router.get("/{fn_id}", response_model=FunctionOut)
async def get_function(
    fn_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(UserFunction, fn_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="函数不存在")
    await _owned_bot(row.bot_id, current_user, db)
    return _to_out(row)


@router.patch("/{fn_id}", response_model=FunctionOut)
async def update_function(
    fn_id: int,
    payload: FunctionUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(UserFunction, fn_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="函数不存在")
    await _owned_bot(row.bot_id, current_user, db)

    data = payload.model_dump(exclude_unset=True)
    if "triggers" in data and data["triggers"] is not None:
        row.triggers = json.dumps(data.pop("triggers"), ensure_ascii=False)
    if "config" in data and data["config"] is not None:
        row.config_json = json.dumps(data.pop("config"), ensure_ascii=False)
    for key, value in data.items():
        setattr(row, key, value)

    await db.commit()
    await db.refresh(row)
    return _to_out(row)


@router.delete("/{fn_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_function(
    fn_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(UserFunction, fn_id)
    if row is None:
        return
    await _owned_bot(row.bot_id, current_user, db)
    await db.delete(row)
    await db.commit()


@router.post("/{fn_id}/run", response_model=FunctionRunOut)
async def run_function(
    fn_id: int,
    payload: FunctionRunIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """不接真实流量，直接跑一次看返回和报错。"""
    row = await db.get(UserFunction, fn_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="函数不存在")
    bot = await _owned_bot(row.bot_id, current_user, db)

    try:
        config = json.loads(row.config_json or "{}")
    except (TypeError, ValueError):
        config = {}

    started = time.perf_counter()
    result = await run_user_code(
        row.code,
        payload={
            "event": {
                "type": "message",
                "scene": payload.scene,
                "event_type": "TEST",
                "content": payload.content,
                "author": payload.author,
            },
            "config": config,
            "bot": {"appid": bot.bot_appid, "name": bot.bot_name, "id": bot.id},
        },
        timeout_seconds=(row.timeout_ms or 5000) / 1000,
    )
    elapsed = int((time.perf_counter() - started) * 1000)

    if result.get("error"):
        row.last_error = str(result["error"])[:500]
        await db.commit()
        return FunctionRunOut(ok=False, error=result["error"], duration_ms=elapsed)

    row.run_count = (row.run_count or 0) + 1
    row.last_error = None
    await db.commit()
    return FunctionRunOut(ok=True, reply=result.get("reply"), duration_ms=elapsed)
