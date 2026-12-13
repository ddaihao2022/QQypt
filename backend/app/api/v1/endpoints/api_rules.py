"""自定义 API 规则：CRUD + 试跑。

试跑（``/test``）会**真的发一次 HTTP 请求**，但不会往 QQ 发消息——用户要的就是
「先看看这个接口返回什么、模板会变成什么」，所以这一步必须真打，不能假模拟。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.base import get_db
from app.models.api_rule import CustomApiRule
from app.models.bot import Bot
from app.models.user import User
from app.schemas.api_rule import (
    ApiRuleIn,
    ApiRuleList,
    ApiRuleOut,
    ApiRuleTestIn,
    ApiRuleUpdate,
)
from app.services.custom_api import parse_triggers, run_rule

router = APIRouter()


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


async def _owned_rule(rule_id: int, user: User, db: AsyncSession) -> CustomApiRule:
    rule = await db.get(CustomApiRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="规则不存在")
    bot = (
        await db.execute(
            select(Bot).where(Bot.id == rule.bot_id, Bot.user_id == user.id)
        )
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="规则不存在")
    return rule


def _to_out(rule: CustomApiRule) -> ApiRuleOut:
    return ApiRuleOut(
        id=rule.id,
        bot_id=rule.bot_id,
        name=rule.name,
        enabled=bool(rule.enabled),
        priority=rule.priority or 0,
        triggers=parse_triggers(rule),
        arg_separator=rule.arg_separator or "#",
        result_separator=rule.result_separator if rule.result_separator is not None else "\n",
        scene=rule.scene or "all",
        http_method=(rule.http_method or "GET").upper(),
        url_template=rule.url_template or "",
        headers_json=rule.headers_json or "{}",
        body_template=rule.body_template,
        timeout_seconds=rule.timeout_seconds or 10,
        unicode_decode=bool(rule.unicode_decode),
        reply_kind=rule.reply_kind or "text",
        reply_template=rule.reply_template or "",
        quote_reply=bool(rule.quote_reply),
        before_enabled=bool(rule.before_enabled),
        before_template=rule.before_template,
        after_enabled=bool(rule.after_enabled),
        after_template=rule.after_template,
        recall_seconds=rule.recall_seconds or 0,
        error_enabled=bool(rule.error_enabled),
        error_reply=rule.error_reply,
        owner_only=bool(rule.owner_only),
        c2c_owner_only=bool(rule.c2c_owner_only),
        run_count=rule.run_count or 0,
        last_error=rule.last_error,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


def _apply(rule: CustomApiRule, payload) -> None:
    """把入参写进模型；triggers 走 JSON 序列化，其余字段一一对应。"""
    data = payload.model_dump(exclude_unset=True, exclude={"bot_id"}) if hasattr(
        payload, "model_dump"
    ) else {}
    for key, value in data.items():
        if key == "triggers":
            if value is not None:
                rule.triggers = json.dumps(value, ensure_ascii=False)
            continue
        setattr(rule, key, value)


@router.get("", response_model=ApiRuleList)
async def list_rules(
    bot_id: int = Query(...),
    enabled: str | None = Query(None, description="true/false 过滤"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, current_user, db)

    cond = [CustomApiRule.bot_id == bot_id]
    if enabled in ("true", "false"):
        cond.append(CustomApiRule.enabled.is_(enabled == "true"))

    total = (
        await db.execute(select(func.count()).select_from(CustomApiRule).where(*cond))
    ).scalar_one()
    rows = (
        await db.execute(
            select(CustomApiRule)
            .where(*cond)
            .order_by(CustomApiRule.priority.desc(), CustomApiRule.id.asc())
        )
    ).scalars().all()
    return ApiRuleList(total=total, items=[_to_out(r) for r in rows])


@router.post("", response_model=ApiRuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(
    payload: ApiRuleIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(payload.bot_id, current_user, db)

    rule = CustomApiRule(bot_id=payload.bot_id)
    _apply(rule, payload)
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    return _to_out(rule)


@router.get("/{rule_id}", response_model=ApiRuleOut)
async def get_rule(
    rule_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return _to_out(await _owned_rule(rule_id, current_user, db))


@router.patch("/{rule_id}", response_model=ApiRuleOut)
async def update_rule(
    rule_id: int,
    payload: ApiRuleUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rule = await _owned_rule(rule_id, current_user, db)
    _apply(rule, payload)
    await db.commit()
    await db.refresh(rule)
    return _to_out(rule)


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(
    rule_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rule = await _owned_rule(rule_id, current_user, db)
    await db.delete(rule)
    await db.commit()


@router.post("/{rule_id}/clone", response_model=ApiRuleOut, status_code=status.HTTP_201_CREATED)
async def clone_rule(
    rule_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    src = await _owned_rule(rule_id, current_user, db)
    copy = CustomApiRule(
        bot_id=src.bot_id,
        name=f"{src.name} 副本"[:120],
        enabled=src.enabled,
        priority=src.priority,
        triggers=src.triggers,
        arg_separator=src.arg_separator,
        result_separator=src.result_separator,
        scene=src.scene,
        http_method=src.http_method,
        url_template=src.url_template,
        headers_json=src.headers_json,
        body_template=src.body_template,
        timeout_seconds=src.timeout_seconds,
        unicode_decode=src.unicode_decode,
        reply_kind=src.reply_kind,
        reply_template=src.reply_template,
        quote_reply=src.quote_reply,
        before_enabled=src.before_enabled,
        before_template=src.before_template,
        after_enabled=src.after_enabled,
        after_template=src.after_template,
        recall_seconds=src.recall_seconds,
        error_enabled=src.error_enabled,
        error_reply=src.error_reply,
        owner_only=src.owner_only,
        c2c_owner_only=src.c2c_owner_only,
    )
    db.add(copy)
    await db.commit()
    await db.refresh(copy)
    return _to_out(copy)


def _fake_msg(payload: ApiRuleTestIn):
    """构造一个「假的入站消息」，让 run_rule 的变量替换能取到值。"""
    return SimpleNamespace(
        scene=payload.scene,
        content=payload.text,
        msg_id="TEST_MSG_ID",
        group_openid=payload.group_id or "TEST_GROUP_OPENID",
        user_openid=payload.user_id or "TEST_USER_OPENID",
        channel_id=None,
        event_type="GROUP_AT_MESSAGE_CREATE" if payload.scene == "group" else "C2C_MESSAGE_CREATE",
        author_name="控制台",
    )


@router.post("/{rule_id}/test")
async def test_rule(
    rule_id: int,
    payload: ApiRuleTestIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """试跑：真发 HTTP 请求，但**不往 QQ 发消息**。"""
    rule = await _owned_rule(rule_id, current_user, db)
    bot = await db.get(Bot, rule.bot_id)

    result = await run_rule(
        rule,
        bot,
        _fake_msg(payload),
        dry_run=True,
        text=payload.text,
        button_data=payload.button_data,
    )

    if result.matched and not result.error:
        rule.run_count = (rule.run_count or 0) + 1
        rule.last_error = None
        await db.commit()
    elif result.error:
        rule.last_error = result.error[:500]
        await db.commit()

    return result.as_dict()
