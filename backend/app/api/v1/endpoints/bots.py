"""机器人绑定与管理。

绑定流程（QQ 官方唯一可行路径）：
1. 用户把 AppID / AppSecret 填进来；
2. 平台立刻调 ``/users/@me`` 校验 —— 校验不过就是密钥错了，当场告诉用户；
3. 通过后把 AppSecret 加密落库，并把「回调地址」交给用户；
4. 用户去 QQ 开放平台后台把这个地址填上，QQ 会推一次 op=13 校验，
   通过后 ``callback_verified`` 置真，机器人正式在线。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1.endpoints.callback import callback_url as build_callback_url
from app.core.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret, mask_secret
from app.core.audit import record_profile
from app.core.events import (
    DEFAULT_INTENTS,
    EVENT_SPECS,
    describe_intents,
    resolve_intents,
)
from app.db.base import get_db
from app.models.bot import Bot, BotStatus
from app.models.event import BotEvent, MessageQuotaUsage
from app.models.user import User
from app.schemas.bot import (
    BindResult,
    BotCreate,
    BotListOut,
    BotOut,
    BotQuotaOut,
    BotUpdate,
    EventListOut,
    EventOut,
    GatewayStatusOut,
    SubscriptionUpdate,
    TransportUpdate,
)
from app.services import message_quota
from app.services.qq_api import invalidate_token, verify_credentials

logger = logging.getLogger(__name__)
router = APIRouter()


# ---------------------------------------------------------------- 工具


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


def _to_out(bot: Bot, today: tuple[int, int] | None = None) -> BotOut:
    try:
        subs = json.loads(bot.subscribed_events or "[]")
    except (TypeError, ValueError):
        subs = []
    intents = bot.ws_intents or 0
    today_received, today_sent = today or (0, 0)
    return BotOut(
        id=bot.id,
        appid=bot.bot_appid,
        name=bot.bot_name,
        avatar=bot.bot_avatar,
        remark=bot.remark,
        status=bot.status,
        secret_masked=mask_secret(bot.bot_secret),
        callback_url=build_callback_url(bot.bot_appid),
        callback_verified=bool(bot.callback_verified),
        transport=getattr(bot, "transport", "webhook") or "webhook",
        ws_status=getattr(bot, "ws_status", "offline") or "offline",
        ws_last_error=bot.ws_last_error,
        ws_intents=intents or None,
        ws_intents_detail=describe_intents(intents),
        subscribed_events=subs if isinstance(subs, list) else [],
        quota=bot.quota or 0,
        quota_used=bot.quota_used or 0,
        message_received=bot.message_received or 0,
        message_sent=bot.message_sent or 0,
        today_received=int(today_received or 0),
        today_sent=int(today_sent or 0),
        last_event_at=bot.last_event_at,
        last_error=bot.last_error,
        created_at=bot.created_at,
    )


async def _today_usage(
    db: AsyncSession, bot_ids: list[int]
) -> dict[int, tuple[int, int]]:
    """今日（UTC）每个机器人的收发量，来自 message_quota_usage。

    列表页要显示「今日收发」，不能拿 bots.message_received（那是历史累计），
    否则刚绑的机器人会显示 0，老机器人又会显示成天文数字。
    """
    if not bot_ids:
        return {}
    day = datetime.utcnow().strftime("%Y-%m-%d")
    rows = await db.execute(
        select(
            MessageQuotaUsage.bot_id,
            MessageQuotaUsage.received,
            MessageQuotaUsage.sent,
        ).where(
            MessageQuotaUsage.bot_id.in_(bot_ids),
            MessageQuotaUsage.day == day,
        )
    )
    return {row[0]: (int(row[1] or 0), int(row[2] or 0)) for row in rows}


async def _to_out_live(db: AsyncSession, bot: Bot) -> BotOut:
    usage = await _today_usage(db, [bot.id])
    return _to_out(bot, usage.get(bot.id))



# ---------------------------------------------------------------- 绑定


@router.post("", response_model=BindResult, status_code=status.HTTP_201_CREATED)
async def bind_bot(
    payload: BotCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """绑定机器人：校验凭据 → 加密落库 → 返回回调地址。"""
    # 套餐限制机器人数（0 表示不限）
    from app.services import plans as plan_service

    plan, _sub = await plan_service.plan_of(db, current_user.id)
    if plan is None:
        plan = await plan_service.free_plan(db)
    limit = int(getattr(plan, "bot_limit", 0) or 0) if plan else 0
    # 默认只卡「发送额度」这一条计费口径；机器人数限制要先在配置里打开
    is_admin = getattr(current_user.role, "value", current_user.role) == "admin"
    limit_on = settings.PLAN_ENFORCE_LIMITS and not settings.DEBUG
    if limit_on and limit > 0 and not is_admin:
        owned = int(
            (
                await db.execute(select(func.count(Bot.id)).where(Bot.user_id == current_user.id))
            ).scalar_one()
            or 0
        )
        if owned >= limit:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"当前套餐（{plan.name}）最多绑定 {limit} 个机器人，"
                    "可以在「账户 → 套餐」里升级后再添加"
                ),
            )
    appid = payload.appid.strip()
    secret = payload.secret.strip()

    exists = (
        await db.execute(select(Bot).where(Bot.bot_appid == appid))
    ).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该 AppID 已被绑定；如果是你的旧机器人，请先在原账号下解绑",
        )

    # 昵称与备注是两件事：
    #   bot_name —— QQ 上的真实昵称，只在拿到官方数据时更新，绝不用备注覆盖；
    #   remark   —— 用户备注，留空时默认取真实昵称（省得列表里一片「未命名」）。
    real_name: str | None = None
    avatar = None

    if not payload.skip_verify:
        check = await verify_credentials(appid, secret)
        if not check["ok"]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=check["error"])
        info = check["bot"] or {}
        real_name = (info.get("name") or "").strip() or None
        avatar = info.get("avatar")

    bot_name = real_name or appid
    remark = (payload.remark or "").strip() or real_name

    bot = Bot(
        user_id=current_user.id,
        bot_appid=appid,
        bot_secret=encrypt_secret(secret),
        bot_name=bot_name,
        bot_avatar=avatar,
        remark=remark,
        status=BotStatus.ACTIVE,
        quota=100000,
        quota_used=0,
        message_received=0,
        message_sent=0,
        callback_verified=False,
        transport=payload.transport,
        # WS 没选过能力位时必须给默认值，否则 Identify 里 intents=0：
        # 网关照样显示 online，但一条消息都收不到
        ws_intents=DEFAULT_INTENTS if payload.transport == "websocket" else 0,
        ws_status="offline",
    )
    db.add(bot)
    await db.commit()
    await db.refresh(bot)

    # 选的是 WebSocket：绑定完直接把连接拉起来，用户不用再去详情页点一次
    ws_started = False
    if payload.transport == "websocket":
        from app.services.qq_gateway import manager as gateway_manager

        result = await gateway_manager.start_bot(bot.id)
        ws_started = bool(result.get("ok"))

    # 绑定即留一条资料快照，之后每次刷新只有真的变了才追加
    await record_profile(db, bot=bot, source="bind", changed_by=current_user.id)
    await db.commit()

    url = build_callback_url(appid)

    # 回调地址对 QQ 到底能不能用：https / 端口 / 是否本机地址
    from app.api.v1.endpoints.callback import callback_check

    callback_ok, callback_hint = callback_check()

    if payload.transport == "websocket":
        message = (
            "绑定成功，已按 WebSocket 接入并开始连接网关"
            if ws_started
            else "绑定成功，但 WebSocket 连接没起来；可以到详情页点「重连」看具体原因"
        )
    elif not callback_ok:
        message = f"绑定成功，但回调地址还不能用：{callback_hint}"
    else:
        message = f"绑定成功。请到 QQ 开放平台把回调地址改成 {url}"

    return BindResult(
        ok=True,
        message=message,
        bot=_to_out(bot),
        callback_url=url,
        callback_ok=callback_ok,
        callback_hint=callback_hint,
    )


@router.get("", response_model=BotListOut)
async def list_bots(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    total = (
        await db.execute(
            select(func.count(Bot.id)).where(Bot.user_id == current_user.id)
        )
    ).scalar_one()

    bots = (
        await db.execute(
            select(Bot)
            .where(Bot.user_id == current_user.id)
            .order_by(Bot.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()

    usage = await _today_usage(db, [b.id for b in bots])
    return BotListOut(
        total=total,
        bots=[_to_out(b, usage.get(b.id)) for b in bots],
    )


# ---------------------------------------------------------------- 单个机器人

# 注意：静态路径必须写在 /{bot_id} 之前，否则会被当成 bot_id 解析


@router.get("/callback-template", response_model=dict)
async def callback_template(current_user: User = Depends(get_current_user)):
    """给前端提示用：所有机器人的回调地址都是同一个前缀 + appid。"""
    return {
        "pattern": f"{build_callback_url('{appid}')}",
        "note": "QQ 开放平台后台的「回调地址」填这个，一个机器人一条",
    }


@router.get("/{bot_id}", response_model=BotOut)
async def get_bot(
    bot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await _to_out_live(db, await _owned_bot(bot_id, current_user, db))


@router.patch("/{bot_id}", response_model=BotOut)
async def update_bot(
    bot_id: int,
    payload: BotUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)

    if payload.remark is not None:
        bot.remark = payload.remark
    if payload.ip_whitelist is not None:
        bot.ip_whitelist = payload.ip_whitelist
    if payload.status is not None:
        bot.status = payload.status

    if payload.secret is not None:
        check = await verify_credentials(bot.bot_appid, payload.secret)
        if not check["ok"]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=check["error"])
        bot.bot_secret = encrypt_secret(payload.secret)
        invalidate_token(bot.bot_appid)
        bot.callback_verified = False  # 换密钥后 QQ 侧签名也变了，需重新校验

    await db.commit()
    await db.refresh(bot)
    return await _to_out_live(db, bot)


@router.delete("/{bot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bot(
    bot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.models.plugin import PluginInstall
    from app.services.plugin_runtime import log_buffer, reset_instance
    from app.services.qq_gateway import manager as gateway_manager

    bot = await _owned_bot(bot_id, current_user, db)

    # 安装记录会被级联删除，但运行时的子进程/日志是内存里的，得自己收尾
    install_ids = (
        await db.execute(select(PluginInstall.id).where(PluginInstall.bot_id == bot.id))
    ).scalars().all()

    # WebSocket 通道的机器人在删之前要先断开，否则那条连接会一直占着 AppID
    try:
        await gateway_manager.stop_bot(bot.id)
    except Exception as exc:  # 网关没起也不该挡住删除
        logger.warning("删除机器人时停止网关失败（bot=%s）：%s", bot.id, exc)

    invalidate_token(bot.bot_appid)
    await db.delete(bot)
    await db.commit()

    for install_id in install_ids:
        await reset_instance(install_id)
        log_buffer.clear(install_id)


@router.post("/{bot_id}/verify", response_model=BindResult)
async def verify_bot(
    bot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重新校验凭据并刷新昵称头像。回调是否打通要看 callback_verified。"""
    bot = await _owned_bot(bot_id, current_user, db)
    check = await verify_credentials(bot.bot_appid, decrypt_secret(bot.bot_secret))
    if not check["ok"]:
        bot.last_error = check["error"]
        await db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=check["error"])

    info = check["bot"] or {}
    real_name = (info.get("name") or "").strip()
    # 真实昵称永远以官方为准；备注只在为空时补成昵称，不覆盖用户自己填的
    if real_name:
        bot.bot_name = real_name
    if not (bot.remark or "").strip() and bot.bot_name:
        bot.remark = bot.bot_name
    if info.get("avatar"):
        bot.bot_avatar = info["avatar"]
    bot.last_error = None
    await db.commit()
    await db.refresh(bot)

    await record_profile(db, bot=bot, source="verify", changed_by=current_user.id)
    await db.commit()

    url = build_callback_url(bot.bot_appid)
    hint = (
        "回调已验证，消息链路正常"
        if bot.callback_verified
        else f"凭据有效，但还没收到 QQ 的回调校验；请确认开放平台后台填的是 {url}"
    )
    return BindResult(ok=True, message=hint, bot=_to_out(bot), callback_url=url)


@router.get("/{bot_id}/quota", response_model=BotQuotaOut)
async def bot_quota(
    bot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    day = datetime.utcnow().strftime("%Y-%m-%d")
    usage = (
        await db.execute(
            select(MessageQuotaUsage).where(
                MessageQuotaUsage.bot_id == bot.id, MessageQuotaUsage.day == day
            )
        )
    ).scalar_one_or_none()

    account_left = await message_quota.balance_of(db, bot.user_id)
    return BotQuotaOut(
        bot_id=bot.id,
        quota=bot.quota or 0,
        quota_used=bot.quota_used or 0,
        quota_remaining=max(0, (bot.quota or 0) - (bot.quota_used or 0)),
        today_received=usage.received if usage else 0,
        today_sent=usage.sent if usage else 0,
        quota_expires_at=getattr(bot, "quota_expires_at", None),
        # 账户共享池对这台机器人同样可用，单独给一份余量，前端才能解释「为什么还能发」
        account_quota=account_left,
        account_quota_remaining=account_left,
        account_quota_expires_at=await message_quota.account_expiry(db, bot.user_id),
    )


@router.get("/{bot_id}/events", response_model=EventListOut)
async def bot_events(
    bot_id: int,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    only_message: bool = Query(True, description="只看消息类事件"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)

    cond = [BotEvent.bot_id == bot.id]
    if only_message:
        cond.append(
            BotEvent.event_type.in_(
                ["GROUP_AT_MESSAGE_CREATE", "C2C_MESSAGE_CREATE",
                 "AT_MESSAGE_CREATE", "MESSAGE_CREATE"]
            )
        )

    total = (
        await db.execute(select(func.count(BotEvent.id)).where(*cond))
    ).scalar_one()
    rows = (
        await db.execute(
            select(BotEvent).where(*cond).order_by(BotEvent.id.desc()).offset(skip).limit(limit)
        )
    ).scalars().all()

    return EventListOut(
        total=total,
        events=[
            EventOut(
                id=e.id,
                event_type=e.event_type,
                scene=e.scene,
                content=e.content,
                author_name=e.author_name,
                status=e.status,
                source=e.source,
                reply_summary=e.reply_summary,
                error=e.error,
                latency_ms=e.latency_ms,
                created_at=e.created_at,
            )
            for e in rows
        ],
    )


# ---------------------------------------------------------------- 接入通道


async def _gateway_status(bot: Bot) -> GatewayStatusOut:
    from app.api.v1.endpoints.callback import callback_port_ok
    from app.services.qq_gateway import manager as gateway_manager

    live = gateway_manager.status(bot.id)
    port_ok, port_hint = callback_port_ok()
    intents = bot.ws_intents or 0
    return GatewayStatusOut(
        bot_id=bot.id,
        transport=getattr(bot, "transport", "webhook") or "webhook",
        status=live.get("status") or getattr(bot, "ws_status", "offline") or "offline",
        running=bool(live.get("running")),
        last_error=live.get("last_error") or bot.ws_last_error,
        session_id=live.get("session_id"),
        seq=live.get("seq"),
        intents=intents,
        intents_detail=describe_intents(intents),
        callback_url=build_callback_url(bot.bot_appid),
        callback_port_ok=port_ok,
        callback_port_hint=port_hint,
    )


@router.patch("/{bot_id}/transport", response_model=GatewayStatusOut)
async def set_transport(
    bot_id: int,
    payload: TransportUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """切换接入通道。

    ``webhook``：把返回的 callback_url 填进 QQ 开放平台的回调地址；
    ``websocket``：平台主动连网关，不需要公网回调，但要先在开放平台关掉 Webhook。

    两边必须保持一致，否则消息不会到达。
    """
    from app.services.qq_gateway import manager as gateway_manager

    bot = await _owned_bot(bot_id, current_user, db)
    bot.transport = payload.transport
    if payload.intents is not None:
        bot.ws_intents = resolve_intents(payload.intents)
    elif not bot.ws_intents:
        # 切到 WS 但还没选过能力位：必须给默认值。
        # 否则 Identify 里 intents=0 —— 网关照样显示 online，但一条消息都收不到。
        bot.ws_intents = DEFAULT_INTENTS
    await db.commit()
    await db.refresh(bot)

    if payload.transport == "websocket":
        if payload.auto_start:
            result = await gateway_manager.start_bot(bot.id)
            if not result.get("ok"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail=result.get("message")
                )
    else:
        await gateway_manager.stop_bot(bot.id)

    await db.refresh(bot)
    return await _gateway_status(bot)


@router.get("/{bot_id}/gateway", response_model=GatewayStatusOut)
async def get_gateway_status(
    bot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """当前连接状态：WS 是否在线、订阅了哪些能力位、回调端口是否合规。"""
    bot = await _owned_bot(bot_id, current_user, db)
    return await _gateway_status(bot)


@router.post("/{bot_id}/gateway/{action}", response_model=dict)
async def gateway_action(
    bot_id: int,
    action: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动启停 / 重连 WebSocket。action: start | stop | restart"""
    from app.services.qq_gateway import manager as gateway_manager

    if action not in ("start", "stop", "restart"):
        raise HTTPException(status_code=400, detail="action 只能是 start / stop / restart")

    bot = await _owned_bot(bot_id, current_user, db)
    if action == "start" or action == "restart":
        bot.transport = "websocket"
        await db.commit()

    if action == "start":
        result = await gateway_manager.start_bot(bot.id)
    elif action == "stop":
        result = await gateway_manager.stop_bot(bot.id)
    else:
        result = await gateway_manager.restart_bot(bot.id)
    return result


# ---------------------------------------------------------------- 事件订阅


@router.get("/{bot_id}/subscriptions", response_model=dict)
async def get_subscriptions(
    bot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """当前订阅了哪些事件，以及可选的完整清单。"""
    from app.core.events import catalog

    bot = await _owned_bot(bot_id, current_user, db)
    try:
        subscribed = json.loads(bot.subscribed_events or "[]")
    except (TypeError, ValueError):
        subscribed = []
    return {
        "bot_id": bot.id,
        "subscribed": subscribed if isinstance(subscribed, list) else [],
        "all_events": (not subscribed),
        "available": catalog(),
    }


@router.put("/{bot_id}/subscriptions", response_model=dict)
async def set_subscriptions(
    bot_id: int,
    payload: SubscriptionUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """设定要处理的事件类型；传空数组表示全部事件都要。"""
    bot = await _owned_bot(bot_id, current_user, db)

    unknown = [e for e in payload.events if e not in EVENT_SPECS]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"未知事件类型：{', '.join(unknown[:5])}",
        )

    bot.subscribed_events = json.dumps(payload.events, ensure_ascii=False)
    await db.commit()
    return {"ok": True, "subscribed": payload.events, "all_events": not payload.events}


# ======================================================================
# 以下为追加区：群管理 + 批量机器人操作
# ----------------------------------------------------------------------
# 上面的端点一行未动，这里的代码全部是新增。
# 群管理能力在 app.services.qq_api 里已经封装好（get_group_info /
# list_group_members / ...），本层只做四件事：
#   1. 校验机器人归属（_owned_bot）
#   2. 解密 AppSecret 造客户端
#   3. 转发调用
#   4. 把 QQ 的业务错误码原样翻成 400 交给前端
# ======================================================================

import asyncio  # noqa: E402  —— 追加区自用，放在末尾避免动上方代码
import httpx  # noqa: E402
from typing import Any, Optional  # noqa: E402

from pydantic import BaseModel, Field  # noqa: E402

from app.services.qq_api import QQApiError, QQBotApi  # noqa: E402


# ---------------------------------------------------------------- 工具


def _bot_client(bot: Bot) -> QQBotApi:
    """按库里的密文还原出可用的 API 客户端。"""
    try:
        secret = decrypt_secret(bot.bot_secret)
    except Exception as exc:  # 主密钥轮换过，旧密文解不开
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"机器人密钥无法解密，请重新填写 AppSecret：{exc}",
        ) from exc
    return QQBotApi(bot.bot_appid, secret)


async def _qq(coro):
    """统一把 QQ 侧错误翻成 400，detail 里原样带错误码与已翻译的原因。

    群管理接口要求机器人是群管理员，官方会回 11282 / 1100301 之类的码；
    前端直接把 detail 显示给用户、让他去群里给机器人授权即可。
    所以这里绝不吞异常、也不改写错误码。
    """
    try:
        return await coro
    except QQApiError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"[{exc.code}] {exc.message}",
        ) from exc
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"[network] 调用 QQ 接口失败：{exc}",
        ) from exc


# ---------------------------------------------------------------- 请求体


class RemoveMembersIn(BaseModel):
    member_openids: list[str] = Field(default_factory=list, description="要移除的成员 openid")
    reject_future: bool = Field(False, description="同时拒绝该用户后续的入群申请")


class BlacklistIn(BaseModel):
    member_openids: list[str] = Field(default_factory=list)


class MuteIn(BaseModel):
    member_openid: str = Field(..., min_length=1)
    mute_seconds: int = Field(0, ge=0, le=2592000, description="0 表示解除禁言，最长 30 天")


class ApproveJoinIn(BaseModel):
    approve: bool = Field(True)
    reason: str = Field("", max_length=200)


# ---------------------------------------------------------------- 群信息


@router.get("/{bot_id}/groups/{group_openid}/info", response_model=dict)
async def group_info(
    bot_id: int,
    group_openid: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """群基本信息。机器人得先在群里，否则官方会报错。"""
    bot = await _owned_bot(bot_id, current_user, db)
    return await _qq(_bot_client(bot).get_group_info(group_openid))


@router.get("/{bot_id}/groups/{group_openid}/members", response_model=dict)
async def group_members(
    bot_id: int,
    group_openid: str,
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    return await _qq(
        _bot_client(bot).list_group_members(group_openid, limit=limit, offset=offset)
    )


@router.get("/{bot_id}/groups/{group_openid}/members/{member_openid}", response_model=dict)
async def group_member(
    bot_id: int,
    group_openid: str,
    member_openid: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    return await _qq(_bot_client(bot).get_group_member(group_openid, member_openid))


@router.delete("/{bot_id}/groups/{group_openid}/members", response_model=dict)
async def remove_members(
    bot_id: int,
    group_openid: str,
    payload: RemoveMembersIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量移除群成员；``reject_future`` 顺带拒掉后续入群申请。"""
    bot = await _owned_bot(bot_id, current_user, db)
    if not payload.member_openids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="member_openids 不能为空")
    return await _qq(
        _bot_client(bot).remove_group_members(
            group_openid, payload.member_openids, reject_future=payload.reject_future
        )
    )


# ---------------------------------------------------------------- 黑名单


@router.get("/{bot_id}/groups/{group_openid}/blacklist", response_model=dict)
async def group_blacklist(
    bot_id: int,
    group_openid: str,
    limit: int = Query(100, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    return await _qq(_bot_client(bot).get_group_blacklist(group_openid, limit=limit))


@router.post("/{bot_id}/groups/{group_openid}/blacklist", response_model=dict)
async def add_group_blacklist(
    bot_id: int,
    group_openid: str,
    payload: BlacklistIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    if not payload.member_openids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="member_openids 不能为空")
    return await _qq(
        _bot_client(bot).update_group_blacklist(group_openid, payload.member_openids)
    )


@router.delete("/{bot_id}/groups/{group_openid}/blacklist", response_model=dict)
async def remove_group_blacklist(
    bot_id: int,
    group_openid: str,
    payload: BlacklistIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    if not payload.member_openids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="member_openids 不能为空")
    return await _qq(
        _bot_client(bot).update_group_blacklist(
            group_openid, payload.member_openids, remove=True
        )
    )


# ---------------------------------------------------------------- 禁言


@router.post("/{bot_id}/groups/{group_openid}/mute", response_model=dict)
async def mute_group_member(
    bot_id: int,
    group_openid: str,
    payload: MuteIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """群禁言：``mute_seconds=0`` 解除。"""
    bot = await _owned_bot(bot_id, current_user, db)
    return await _qq(
        _bot_client(bot).set_member_mute(
            group_openid, payload.member_openid, payload.mute_seconds
        )
    )


@router.get(
    "/{bot_id}/groups/{group_openid}/members/{member_openid}/mute", response_model=dict
)
async def get_member_mute(
    bot_id: int,
    group_openid: str,
    member_openid: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查某成员当前的禁言状态。"""
    bot = await _owned_bot(bot_id, current_user, db)
    return await _qq(_bot_client(bot).get_member_mute(group_openid, member_openid))


# ---------------------------------------------------------------- 入群申请


@router.get("/{bot_id}/groups/{group_openid}/join-requests", response_model=dict)
async def join_requests(
    bot_id: int,
    group_openid: str,
    limit: int = Query(20, ge=1, le=100),
    cursor: Optional[str] = Query(None, description="上一页返回的 cursor"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    return await _qq(
        _bot_client(bot).list_join_requests(group_openid, limit=limit, cursor=cursor)
    )


@router.post(
    "/{bot_id}/groups/{group_openid}/join-requests/{request_id}/approve",
    response_model=dict,
)
async def approve_join_request(
    bot_id: int,
    group_openid: str,
    request_id: str,
    payload: ApproveJoinIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """通过 / 拒绝入群申请；``request_id`` 就是 GROUP_JOIN_REQUEST 事件里的那个。"""
    bot = await _owned_bot(bot_id, current_user, db)
    return await _qq(
        _bot_client(bot).approve_join_request(
            group_openid,
            request_id,
            approve=payload.approve,
            reason=payload.reason or "",
        )
    )


# ======================================================================
# 批量机器人操作
# ----------------------------------------------------------------------
# 这些路径都是静态段（/bots/batch-xxx），而 FastAPI 是按注册顺序匹配的：
# GET|PATCH|DELETE /bots/{bot_id} 会把 "batch-import" 当成 bot_id 抢走，
# 直接 422。所以这里用子路由定义，最后把它的路由插到 router.routes 前面。
# ======================================================================

batch_router = APIRouter()


class BatchImportItem(BaseModel):
    appid: str = Field(..., min_length=1)
    secret: str = Field(..., min_length=1)
    remark: Optional[str] = Field(None, max_length=100)
    #: 单条覆盖接入通道；留空用整批的默认值
    transport: Optional[str] = Field(None, pattern="^(webhook|websocket)$")


class BatchImportIn(BaseModel):
    items: list[BatchImportItem] = Field(default_factory=list)
    skip_verify: bool = Field(False, description="跳过在线凭据校验（离线导入，不推荐）")
    transport: str = Field(
        "webhook",
        pattern="^(webhook|websocket)$",
        description="整批默认接入通道：webhook 需要公网回调，websocket 平台主动连网关",
    )


class BatchVerifyIn(BaseModel):
    bot_ids: list[int] = Field(default_factory=list)


class BatchResetSecretItem(BaseModel):
    bot_id: int
    secret: str = Field(..., min_length=1)


class BatchResetSecretIn(BaseModel):
    items: list[BatchResetSecretItem] = Field(default_factory=list)


class BatchIpWhitelistIn(BaseModel):
    bot_ids: list[int] = Field(default_factory=list)
    ip_whitelist: Any = Field(None, description="IP 列表，或逗号/换行分隔的字符串")


class IpWhitelistIn(BaseModel):
    ip_whitelist: Any = Field(None)


# ---------------------------------------------------------------- 白名单格式


def _dump_whitelist(value: Any) -> Optional[str]:
    """把前端传来的各种形态统一成「JSON 数组字符串」落库。"""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            # 逗号 / 换行 / 分号分隔都能吃
            cleaned = text.replace(";", ",").replace("，", ",").replace("\n", ",")
            parsed = [part.strip() for part in cleaned.split(",") if part.strip()]
        return json.dumps(parsed, ensure_ascii=False)
    if isinstance(value, (list, tuple, set)):
        return json.dumps(
            [str(item).strip() for item in value if str(item).strip()], ensure_ascii=False
        )
    return json.dumps(value, ensure_ascii=False)


def _load_whitelist(raw: Optional[str]) -> list:
    """库里的 JSON 回显成数组；旧数据是逗号串也能读。"""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return [part.strip() for part in str(raw).replace(";", ",").split(",") if part.strip()]
    if isinstance(parsed, str):
        return [parsed] if parsed else []
    if isinstance(parsed, list):
        return parsed
    return [parsed]


# ---------------------------------------------------------------- 批量导入


@batch_router.post("/batch-import", response_model=dict)
async def batch_import(
    payload: BatchImportIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """逐条导入：单条失败只记录原因，不影响其余条目。

    返回 ``{ok, succeeded[], failed[{appid, reason}]}``；
    ``ok`` 为真表示这一批全部成功。
    """
    succeeded: list[dict] = []
    failed: list[dict] = []

    for item in payload.items:
        appid = (item.appid or "").strip()
        secret = (item.secret or "").strip()
        remark = (item.remark or "").strip() or None

        if len(appid) < 4:
            failed.append({"appid": appid, "reason": "AppID 不合法（至少 4 位）"})
            continue
        if len(secret) < 8:
            failed.append({"appid": appid, "reason": "AppSecret 格式非法（至少 8 位）"})
            continue

        exists = (
            await db.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one_or_none()
        if exists is not None:
            failed.append({"appid": appid, "reason": "已被绑定"})
            continue

        real_name: str | None = None
        avatar = None
        if not payload.skip_verify:
            check = await verify_credentials(appid, secret)
            if not check["ok"]:
                failed.append({"appid": appid, "reason": check["error"] or "凭据校验失败"})
                continue
            info = check["bot"] or {}
            real_name = (info.get("name") or "").strip() or None
            avatar = info.get("avatar")

        # 与单条绑定一致：昵称取官方真实值，备注留空就默认用昵称
        bot_name = real_name or appid
        remark = remark or real_name

        transport = (item.transport or payload.transport or "webhook").strip()
        if transport not in ("webhook", "websocket"):
            failed.append({"appid": appid, "reason": "接入通道只能是 webhook / websocket"})
            continue

        bot = Bot(
            user_id=current_user.id,
            bot_appid=appid,
            bot_secret=encrypt_secret(secret),
            bot_name=bot_name,
            bot_avatar=avatar,
            remark=remark,
            status=BotStatus.ACTIVE,
            quota=100000,
            quota_used=0,
            message_received=0,
            message_sent=0,
            callback_verified=False,
            transport=transport,
            # 与单条绑定同样的坑：WS 不给 intents 会「online 但零消息」
            ws_intents=DEFAULT_INTENTS if transport == "websocket" else 0,
            ws_status="offline",
        )
        db.add(bot)
        try:
            # 逐条提交：一条写失败只回滚这一条
            await db.commit()
            await db.refresh(bot)
        except Exception as exc:  # 唯一索引冲突之类的收尾
            await db.rollback()
            failed.append({"appid": appid, "reason": f"写入失败：{exc}"})
            continue

        # 选了 WebSocket：逐条把网关连接拉起来（失败只影响这一条，记在 ws_started 里）
        ws_started = False
        if transport == "websocket":
            from app.services.qq_gateway import manager as gateway_manager

            try:
                ws_started = bool((await gateway_manager.start_bot(bot.id)).get("ok"))
            except Exception as exc:  # 连接起不来不该让整批失败
                logger.warning("批量导入后启动网关失败（bot=%s）：%s", bot.id, exc)

        succeeded.append({"id": bot.id, "appid": bot.bot_appid, "name": bot.bot_name,
                          "transport": transport, "ws_started": ws_started,
                          "bot": _to_out(bot).model_dump()})

    return {
        "ok": not failed,
        "total": len(payload.items),
        "succeeded": succeeded,
        "failed": failed,
    }


# ---------------------------------------------------------------- 批量校验


@batch_router.post("/batch-verify", response_model=dict)
async def batch_verify(
    payload: BatchVerifyIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量重新校验凭据；单个失败只写进结果，不中断整批。"""
    results: list[dict] = []
    dirty = False

    for raw_id in payload.bot_ids:
        try:
            bot_id = int(raw_id)
        except (TypeError, ValueError):
            results.append({"bot_id": raw_id, "appid": None, "ok": False,
                            "error": "bot_id 不合法"})
            continue

        bot = (
            await db.execute(
                select(Bot).where(Bot.id == bot_id, Bot.user_id == current_user.id)
            )
        ).scalar_one_or_none()
        if bot is None:
            results.append({"bot_id": bot_id, "appid": None, "ok": False,
                            "error": "机器人不存在"})
            continue

        try:
            secret = decrypt_secret(bot.bot_secret)
        except Exception as exc:
            results.append({"bot_id": bot_id, "appid": bot.bot_appid, "ok": False,
                            "error": f"密钥无法解密：{exc}"})
            continue

        check = await verify_credentials(bot.bot_appid, secret)
        if not check["ok"]:
            bot.last_error = check["error"]
            dirty = True
            results.append({"bot_id": bot.id, "appid": bot.bot_appid, "ok": False,
                            "error": check["error"]})
            continue

        info = check["bot"] or {}
        real_name = (info.get("name") or "").strip()
        if real_name:
            bot.bot_name = real_name
        if not (bot.remark or "").strip() and bot.bot_name:
            bot.remark = bot.bot_name
        if info.get("avatar"):
            bot.bot_avatar = info["avatar"]
        bot.last_error = None
        dirty = True
        results.append({"bot_id": bot.id, "appid": bot.bot_appid, "ok": True,
                        "error": None})

    if dirty:
        await db.commit()

    ok_count = sum(1 for item in results if item["ok"])
    return {"results": results, "ok_count": ok_count, "fail_count": len(results) - ok_count}


# ---------------------------------------------------------------- 批量换密钥


@batch_router.post("/batch-reset-secret", response_model=dict)
async def batch_reset_secret(
    payload: BatchResetSecretIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量换 AppSecret：新密钥先校验通过，才加密落库并清 token 缓存。"""
    succeeded: list[dict] = []
    failed: list[dict] = []

    for item in payload.items:
        secret = (item.secret or "").strip()

        bot = (
            await db.execute(
                select(Bot).where(Bot.id == item.bot_id, Bot.user_id == current_user.id)
            )
        ).scalar_one_or_none()
        if bot is None:
            failed.append({"bot_id": item.bot_id, "reason": "机器人不存在"})
            continue

        if len(secret) < 8:
            failed.append({"bot_id": item.bot_id, "appid": bot.bot_appid,
                           "reason": "AppSecret 格式非法（至少 8 位）"})
            continue

        check = await verify_credentials(bot.bot_appid, secret)
        if not check["ok"]:
            failed.append({"bot_id": bot.id, "appid": bot.bot_appid,
                           "reason": check["error"] or "新密钥校验失败"})
            continue

        bot.bot_secret = encrypt_secret(secret)
        # 旧 token 是拿旧密钥换的，必须作废，否则会继续用错的凭据
        invalidate_token(bot.bot_appid)
        bot.callback_verified = False  # 换密钥后 QQ 推送签名也变了，要重新校验
        try:
            await db.commit()
            await db.refresh(bot)
        except Exception as exc:
            await db.rollback()
            failed.append({"bot_id": item.bot_id, "appid": bot.bot_appid,
                           "reason": f"写入失败：{exc}"})
            continue

        succeeded.append({"bot_id": bot.id, "appid": bot.bot_appid,
                          "secret_masked": mask_secret(bot.bot_secret)})

    return {"ok": not failed, "succeeded": succeeded, "failed": failed}


# ---------------------------------------------------------------- 批量白名单


@batch_router.patch("/batch-ip-whitelist", response_model=dict)
async def batch_ip_whitelist(
    payload: BatchIpWhitelistIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """一次给多个机器人设同一个 IP 白名单。"""
    stored = _dump_whitelist(payload.ip_whitelist)

    ids: list[int] = []
    for raw_id in payload.bot_ids:
        try:
            value = int(raw_id)
        except (TypeError, ValueError):
            continue
        if value not in ids:
            ids.append(value)

    count = 0
    if ids:
        bots = (
            await db.execute(
                select(Bot).where(Bot.id.in_(ids), Bot.user_id == current_user.id)
            )
        ).scalars().all()
        for bot in bots:
            bot.ip_whitelist = stored
            count += 1
        if count:
            await db.commit()

    return {"ok": count == len(ids), "count": count,
            "requested": len(ids), "ip_whitelist": _load_whitelist(stored)}


# ---------------------------------------------------------------- 单个白名单


@batch_router.get("/{bot_id}/ip-whitelist", response_model=dict)
async def get_ip_whitelist(
    bot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    return {"bot_id": bot.id, "ip_whitelist": _load_whitelist(bot.ip_whitelist)}


@batch_router.put("/{bot_id}/ip-whitelist", response_model=dict)
async def set_ip_whitelist(
    bot_id: int,
    payload: IpWhitelistIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, current_user, db)
    bot.ip_whitelist = _dump_whitelist(payload.ip_whitelist)
    await db.commit()
    await db.refresh(bot)
    return {"bot_id": bot.id, "ip_whitelist": _load_whitelist(bot.ip_whitelist)}


# ---------------------------------------------------------------- 路由排序
# 静态段必须先匹配：把追加区路由整体插到 /{bot_id} 系列之前，
# 否则 /bots/batch-import 会被 /bots/{bot_id} 抢走并报 422。
router.routes[0:0] = list(batch_router.routes)
