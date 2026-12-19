"""交互式会话：把某个群/某个人的对话线程拉出来，并且能直接以机器人身份回话。

数据来源是两处：
- **用户发来的**  → ``bot_events``（direction=in）
- **机器人发出的** → ``send_logs``（direction=out）

两边按 ``scene + target`` 归到同一个会话，按时间合并成线程。

## 实现取舍

聚合目前是「取最近 N 条再在 Python 里分组」。单机器人量级下这比写一堆
UNION/GROUP BY 更直观，也避免了跨表 join 的坑。若将来单机器人事件量到十万级，
应改成 SQL 侧聚合 + 物化会话表。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, user_from_token
from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.db.base import get_db
from app.models.bot import Bot
from app.models.chat import ConversationRead
from app.models.event import BotEvent, MessageQuotaUsage
from app.models.ops import SendLog
from app.models.user import User
from app.schemas.chat import (
    ChatMessageOut,
    ChatMessagesOut,
    ChatReadIn,
    ChatReadOut,
    ChatSendIn,
    ChatSendOut,
    ConversationOut,
    ConversationList,
    TargetOut,
)
from app.services.chat_bus import chat_bus, publish_outbound
from app.services.dispatcher import next_msg_seq
from app.services.qq_api import QQApiError, QQBotApi

logger = logging.getLogger(__name__)
router = APIRouter()

#: SSE 心跳间隔：注释行不触发前端 onmessage，只用来保活与探测断连
HEARTBEAT_SECONDS = 15

#: 只有这些事件算「用户发来的消息」
INBOUND_TYPES = (
    "GROUP_AT_MESSAGE_CREATE",
    "GROUP_MESSAGE_CREATE",
    "C2C_MESSAGE_CREATE",
    "AT_MESSAGE_CREATE",
    "DIRECT_MESSAGE_CREATE",
    "MESSAGE_CREATE",
)

SCAN_LIMIT = 1000

#: 会话按场景分桶；``all`` 是「混在一起看」的入口
SCENES = ("group", "c2c", "channel")
SCENE_LABELS = {"group": "群聊", "c2c": "单聊", "channel": "频道"}

#: 群名缓存：{(bot_id, group_openid): (名称, 过期时间戳)}
#: 群名要调 QQ 接口拿，列表每刷新一次就查一遍太浪费；10 分钟够用了，
#: 失败也缓存 60 秒，免得群被踢/接口抽风时把每个请求都拖慢。
_GROUP_NAME_CACHE: dict[tuple[int, str], tuple[str, float]] = {}
_GROUP_NAME_TTL_OK = 600.0
_GROUP_NAME_TTL_FAIL = 60.0


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在")
    return bot


def _target_of(scene: str, group_openid: str | None, user_openid: str | None, channel_id: str | None) -> str | None:
    if scene == "group":
        return group_openid
    if scene == "c2c":
        return user_openid
    return channel_id


def _short(text: str | None, n: int = 60) -> str:
    if not text:
        return ""
    flat = text.replace("\n", " ").strip()
    return flat if len(flat) <= n else flat[:n] + "…"


def _openid_label(target: str) -> str:
    """拿不到名字时的兜底：不显示一长串 openid，只露前 8 位。"""
    return f"{target[:8]}…" if len(target) > 8 else target


async def _group_name(bot: Bot, group_openid: str) -> str:
    """向 QQ 取真实群名（带缓存）。取不到返回空串，由调用方回退。"""
    key = (bot.id, group_openid)
    hit = _GROUP_NAME_CACHE.get(key)
    if hit and hit[1] > time.time():
        return hit[0]

    name = ""
    try:
        api = QQBotApi(bot.bot_appid, decrypt_secret(bot.bot_secret))
        info = await api.get_group_info(group_openid)
        name = (info or {}).get("group_name") or ""
    except QQApiError as exc:
        logger.info("取群名失败（%s）：[%s] %s", group_openid[:8], exc.code, exc.message)
    except Exception as exc:  # noqa: BLE001
        logger.info("取群名异常（%s）：%s", group_openid[:8], exc)

    _GROUP_NAME_CACHE[key] = (
        name,
        time.time() + (_GROUP_NAME_TTL_OK if name else _GROUP_NAME_TTL_FAIL),
    )
    return name


# ---------------------------------------------------------------- 已读游标


def _inbound_cond(bot_id: int, scene: str, target: str) -> list:
    """入站消息 + 指定会话的三件套过滤条件（线程、已读、引用共用一套）。"""
    cond = [
        BotEvent.bot_id == bot_id,
        BotEvent.scene == scene,
        BotEvent.event_type.in_(INBOUND_TYPES),
    ]
    if scene == "group":
        cond.append(BotEvent.group_openid == target)
    elif scene == "c2c":
        cond.append(BotEvent.user_openid == target)
    else:
        cond.append(BotEvent.channel_id == target)
    return cond


async def _read_cursors(db: AsyncSession, bot_id: int) -> dict[tuple[str, str], int]:
    rows = (
        await db.execute(select(ConversationRead).where(ConversationRead.bot_id == bot_id))
    ).scalars().all()
    return {(r.scene, r.target): r.last_read_event_id for r in rows}


async def _seed_read_cursors(
    db: AsyncSession, bot_id: int, events: list[BotEvent]
) -> dict[tuple[str, str], int]:
    """第一次引入已读游标时，把这批历史消息标成「已读」。

    不这么做的话，老会话一进页面就顶着「25」这种红点——那其实是总条数，
    不是未读，用户只会以为红点坏了。以「第一次打开会话列表」为界，
    这一刻之后进来的消息才算未读。

    并发下两个请求可能同时判定「这个机器人还没有游标」，靠唯一约束
    + ``ON CONFLICT DO NOTHING`` 让先到的赢，另一条静默跳过。
    """
    latest: dict[tuple[str, str], int] = {}
    for e in events:
        target = _target_of(e.scene, e.group_openid, e.user_openid, e.channel_id)
        if not target:
            continue
        key = (e.scene, target)
        if e.id > latest.get(key, 0):
            latest[key] = e.id
    if not latest:
        return {}

    now = datetime.utcnow()
    stmt = pg_insert(ConversationRead).values(
        [
            {
                "bot_id": bot_id,
                "scene": scene,
                "target": target,
                "last_read_event_id": event_id,
                "last_read_at": now,
                "updated_at": now,
            }
            for (scene, target), event_id in latest.items()
        ]
    )
    await db.execute(
        stmt.on_conflict_do_nothing(index_elements=["bot_id", "scene", "target"])
    )
    await db.commit()
    return latest


# ---------------------------------------------------------------- 会话列表


@router.get("/conversations", response_model=ConversationList)
async def list_conversations(
    bot_id: int = Query(...),
    scene: str = Query("all", pattern="^(all|group|c2c|channel)$"),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """会话列表。

    ``scene=all``（默认）把群聊与单聊混在一个列表里，每条都带 ``scene`` 字段，
    前端据此打「群聊/私聊」标签；传具体场景则只返回那一类。

    名称取真实值而不再拿「第一个说话的人」当标题：
    群聊向 QQ 要 ``group_name``，单聊用对方昵称，都拿不到才回退 openid 前 8 位。

    ``unread_count`` 是「还没读过的入站消息数」，不是入站总条数——
    游标落在 ``conversation_reads``，前端打开会话时调 ``POST /chat/read`` 推进。
    """
    bot = await _owned_bot(bot_id, current_user, db)
    scenes = list(SCENES) if scene == "all" else [scene]

    events = (
        await db.execute(
            select(BotEvent)
            .where(
                BotEvent.bot_id == bot_id,
                BotEvent.scene.in_(scenes),
                BotEvent.event_type.in_(INBOUND_TYPES),
            )
            .order_by(BotEvent.id.desc())
            .limit(SCAN_LIMIT)
        )
    ).scalars().all()

    sends = (
        await db.execute(
            select(SendLog)
            .where(SendLog.bot_id == bot_id, SendLog.scene.in_(scenes))
            .order_by(SendLog.id.desc())
            .limit(SCAN_LIMIT)
        )
    ).scalars().all()

    buckets: dict[tuple[str, str], dict[str, Any]] = {}

    cursors = await _read_cursors(db, bot_id)
    if not cursors and events:
        cursors = await _seed_read_cursors(db, bot_id, events)

    def bucket(item_scene: str, target: str) -> dict[str, Any]:
        key = (item_scene, target)
        item = buckets.get(key)
        if item is None:
            item = {
                "scene": item_scene,
                "target": target,
                "nickname": None,
                "last_author": None,
                "last_at": None,
                "last_message": "",
                "in_count": 0,
                "out_count": 0,
                "unread": 0,
            }
            buckets[key] = item
        return item

    for e in events:
        target = _target_of(e.scene, e.group_openid, e.user_openid, e.channel_id)
        if not target:
            continue
        item = bucket(e.scene, target)
        item["in_count"] += 1
        # 红点只算游标之后进来的：游标之前的都是读过的
        if e.id > cursors.get((e.scene, target), 0):
            item["unread"] += 1
        # 只记「谁的昵称」，用来给单聊当标题；群聊标题走真实群名
        if e.author_name and not item["nickname"]:
            item["nickname"] = e.author_name
        if item["last_at"] is None or e.created_at > item["last_at"]:
            item["last_at"] = e.created_at
            item["last_message"] = _short(e.content) if e.content else _short(e.reply_summary)
            item["last_author"] = e.author_name

    for s in sends:
        if not s.target:
            continue
        item = bucket(s.scene, s.target)
        item["out_count"] += 1
        if item["last_at"] is None or s.created_at > item["last_at"]:
            item["last_at"] = s.created_at
            item["last_message"] = _short(s.content)
            item["last_author"] = None

    ordered = sorted(
        buckets.values(),
        key=lambda x: x["last_at"] or datetime.min,
        reverse=True,
    )[:limit]

    out_items: list[ConversationOut] = []
    for i in ordered:
        label, source = "", "openid"
        if i["scene"] == "group":
            label = await _group_name(bot, i["target"])
            source = "group_name" if label else "openid"
        elif i["scene"] == "c2c":
            label = i["nickname"] or ""
            source = "nickname" if label else "openid"
        if not label:
            label = f"{SCENE_LABELS.get(i['scene'], '会话')} {_openid_label(i['target'])}"
            source = "openid"

        out_items.append(
            ConversationOut(
                scene=i["scene"],
                target=i["target"],
                target_label=label,
                label_source=source,
                last_message=i["last_message"],
                last_author=i["last_author"],
                last_at=i["last_at"],
                message_count=i["in_count"] + i["out_count"],
                inbound_count=i["in_count"],
                outbound_count=i["out_count"],
                unread_count=i["unread"],
            )
        )

    return ConversationList(scene=scene, items=out_items)


# ---------------------------------------------------------------- 已读


@router.post("/read", response_model=ChatReadOut)
async def mark_conversation_read(
    payload: ChatReadIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把会话标记为已读：游标推到该会话当前最新一条入站消息。

    游标由服务端自己取，前端不回传事件 id，好处是：
    - 少一条「前端算错 id / 少传一条」的错路；
    - 「打开会话」和「开着页面收到新消息」走同一条路径，不会因为前端慢一拍漏标。

    只往前走（``GREATEST``）：多标签页并发时，晚到的旧请求不能把红点重新点亮。
    """
    await _owned_bot(payload.bot_id, current_user, db)

    latest_id = (
        await db.execute(
            select(func.max(BotEvent.id)).where(
                *_inbound_cond(payload.bot_id, payload.scene, payload.target)
            )
        )
    ).scalar() or 0

    now = datetime.utcnow()
    stmt = pg_insert(ConversationRead).values(
        bot_id=payload.bot_id,
        scene=payload.scene,
        target=payload.target,
        last_read_event_id=latest_id,
        last_read_at=now,
        updated_at=now,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["bot_id", "scene", "target"],
            set_={
                "last_read_event_id": func.greatest(
                    ConversationRead.last_read_event_id, stmt.excluded.last_read_event_id
                ),
                "last_read_at": now,
                "updated_at": now,
            },
        )
    )
    await db.commit()

    return ChatReadOut(
        scene=payload.scene, target=payload.target, last_read_event_id=latest_id
    )


@router.get("/stream")
async def stream_chat(
    request: Request,
    bot_id: int = Query(...),
    scene: str = Query("all", pattern="^(all|group|c2c|channel)$"),
    token: str = Query(..., description="EventSource 不能带 header，用查询参数传 JWT"),
    db: AsyncSession = Depends(get_db),
):
    """会话实时推送（SSE）。

    只推「有新消息了」这件事和它的摘要，不推完整线程——客户端收到后照常调
    ``/chat/messages`` 取最新一页，避免把分页、历史、状态机在两条链路上各写一遍。

    心跳用注释行 ``: ping``，不会触发前端 ``onmessage``，只用来占住连接、
    顺便发现对端已经断开。
    """
    user = await user_from_token(token, db)
    await _owned_bot(bot_id, user, db)

    queue = chat_bus.subscribe(bot_id)
    wanted = None if scene == "all" else scene

    async def _watch_disconnect() -> None:
        """一直读到 http.disconnect 为止。

        比 ``request.is_disconnected()`` 可靠：后者只在星港（Starlette）内部
        缓存了消息时才准，uvicorn 下偶发「客户端走了但服务端还在 ping」，
        连接与队列就一直挂着。
        """
        while True:
            message = await request.receive()
            if message["type"] == "http.disconnect":
                return

    async def event_source():
        watcher = asyncio.create_task(_watch_disconnect())
        try:
            yield (
                "event: ready\n"
                f"data: {json.dumps({'bot_id': bot_id, 'scene': scene}, ensure_ascii=False)}\n\n"
            )
            while True:
                if watcher.done():
                    return
                getter = asyncio.create_task(queue.get())
                done, _pending = await asyncio.wait(
                    {getter, watcher},
                    timeout=HEARTBEAT_SECONDS,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if watcher in done:
                    getter.cancel()
                    return
                if getter not in done:
                    getter.cancel()
                    yield ": ping\n\n"
                    continue

                item = getter.result()
                if wanted and item.get("scene") != wanted:
                    continue
                yield f"event: message\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            if not watcher.done():
                watcher.cancel()
            chat_bus.unsubscribe(bot_id, queue)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # 反代别缓冲，否则「实时」变成「一批一批到」
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/targets", response_model=list[TargetOut])
async def list_targets(
    bot_id: int = Query(...),
    scene: str = Query("group", pattern="^(group|c2c|channel)$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """该机器人出现过的会话目标（从收/发两侧 union 出来）。"""
    data = await list_conversations(
        bot_id=bot_id, scene=scene, limit=200, current_user=current_user, db=db
    )
    return [
        TargetOut(target=i.target, label=i.target_label, last_at=i.last_at) for i in data.items
    ]


# ---------------------------------------------------------------- 消息线程


@router.get("/messages", response_model=ChatMessagesOut)
async def list_messages(
    bot_id: int = Query(...),
    scene: str = Query("group", pattern="^(group|c2c|channel)$"),
    target: str = Query(..., min_length=1),
    before_at: str | None = Query(None, description="翻更早的：传上一页最早一条的 created_at"),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_bot(bot_id, current_user, db)

    cutoff = None
    if before_at:
        try:
            cutoff = datetime.fromisoformat(before_at.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            raise HTTPException(status_code=400, detail="before_at 不是合法时间")

    # 收：按场景匹配对应字段
    ev_cond = _inbound_cond(bot_id, scene, target)
    if cutoff is not None:
        ev_cond.append(BotEvent.created_at < cutoff)

    events = (
        await db.execute(
            select(BotEvent).where(*ev_cond).order_by(BotEvent.created_at.desc()).limit(limit)
        )
    ).scalars().all()

    sl_cond = [SendLog.bot_id == bot_id, SendLog.scene == scene, SendLog.target == target]
    if cutoff is not None:
        sl_cond.append(SendLog.created_at < cutoff)
    sends = (
        await db.execute(
            select(SendLog).where(*sl_cond).order_by(SendLog.created_at.desc()).limit(limit)
        )
    ).scalars().all()

    items: list[ChatMessageOut] = []
    for e in events:
        items.append(
            ChatMessageOut(
                key=f"e{e.id}",
                direction="in",
                kind="text",
                content=e.content or "",
                author=e.author_name,
                status=e.status,
                error=e.error,
                source=e.source,
                event_type=e.event_type,
                msg_id=e.msg_id,
                created_at=e.created_at,
            )
        )
    for s in sends:
        items.append(
            ChatMessageOut(
                key=f"s{s.id}",
                direction="out",
                kind=s.kind,
                content=s.content or "",
                author="机器人",
                status=s.status,
                error=s.error,
                source=None,
                event_type=None,
                msg_id=s.qq_msg_id,
                created_at=s.created_at,
            )
        )

    items.sort(key=lambda x: x.created_at)
    next_before = items[0].created_at.isoformat() if len(items) >= limit else None
    return ChatMessagesOut(scene=scene, target=target, items=items, next_before_at=next_before)


# ---------------------------------------------------------------- 发消息


async def _latest_inbound_event(
    db: AsyncSession, bot_id: int, scene: str, target: str
) -> BotEvent | None:
    """该会话最近一条「用户发来的、带 msg_id」的消息——智能模式引用它。"""
    cond = _inbound_cond(bot_id, scene, target) + [BotEvent.msg_id.isnot(None)]

    return (
        await db.execute(
            select(BotEvent).where(*cond).order_by(BotEvent.created_at.desc()).limit(1)
        )
    ).scalar_one_or_none()


@router.post("/send", response_model=ChatSendOut)
async def send_message(
    payload: ChatSendIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """以机器人身份发一条消息。

    **智能模式（默认）**：先按主动推送发；被 QQ 拒（没有主动消息权限、频控、
    用户关了主动消息等）时，自动改用「引用该会话最近一条用户消息」的被动回复再试一次。
    调用方不需要、也不应该自己填 msg_id —— 后端自己找最近一条并维护递增的 ``msg_seq``。
    """
    bot = await _owned_bot(payload.bot_id, current_user, db)

    if payload.scene not in ("group", "c2c"):
        raise HTTPException(status_code=400, detail="频道场景暂不支持从这里发送")
    if not payload.content.strip() and payload.kind == "text":
        raise HTTPException(status_code=400, detail="内容不能为空")

    markdown = {"content": payload.content} if payload.kind == "markdown" else None
    content = None if markdown else payload.content

    api = QQBotApi(bot.bot_appid, decrypt_secret(bot.bot_secret))

    # 找最近一条可引用的消息：smart 的兜底、passive 的唯一依据
    quote = await _latest_inbound_event(db, bot.id, payload.scene, payload.target)
    quote_msg_id = payload.msg_id or (quote.msg_id if quote else None)

    if payload.mode == "passive" and not quote_msg_id:
        raise HTTPException(
            status_code=400,
            detail="这个会话还没有收到过用户消息，无法引用；请改用主动发送",
        )

    # 尝试顺序：smart = 主动 → 引用最近一条；active = 只主动；passive = 只引用
    if payload.mode == "active":
        plan = ["active"]
    elif payload.mode == "passive":
        plan = ["passive"]
    else:
        plan = ["active"] + (["passive"] if quote_msg_id else [])

    started = datetime.utcnow()
    ok = False
    error_text: str | None = None
    error_code: int | None = None
    qq_msg_id: str | None = None
    attempts: list[str] = []
    used = plan[0]
    used_seq: int | None = None

    for attempt in plan:
        attempts.append(attempt)
        used = attempt
        used_seq = next_msg_seq(bot.id, quote_msg_id) if attempt == "passive" else None
        try:
            if payload.scene == "group":
                result = await api.send_group_message(
                    payload.target,
                    content=content,
                    markdown=markdown,
                    msg_id=quote_msg_id if attempt == "passive" else None,
                    msg_seq=used_seq,
                )
            else:
                result = await api.send_c2c_message(
                    payload.target,
                    content=content,
                    markdown=markdown,
                    msg_id=quote_msg_id if attempt == "passive" else None,
                    msg_seq=used_seq,
                )
            qq_msg_id = (result or {}).get("id")
            ok, error_text, error_code = True, None, None
            break
        except QQApiError as exc:
            ok = False
            error_text = f"[{exc.code}] {exc.message}"
            error_code = exc.code
            logger.info(
                "会话发送失败（%s，%s 模式）：%s", payload.target[:10], attempt, error_text
            )
        except Exception as exc:  # noqa: BLE001
            ok = False
            error_text = str(exc)[:500]
            error_code = None
            logger.info("会话发送异常（%s，%s 模式）：%s", payload.target[:10], attempt, exc)

    latency = int((datetime.utcnow() - started).total_seconds() * 1000)
    passive_used = ok and used == "passive"

    log = SendLog(
        bot_id=bot.id,
        event_id=quote.id if (passive_used and quote) else None,
        scene=payload.scene,
        target=payload.target,
        kind=payload.kind,
        msg_type=2 if payload.kind == "markdown" else 0,
        content=payload.content[:2000],
        passive=passive_used,
        msg_seq=used_seq if passive_used else None,
        status="success" if ok else "failed",
        error_code=error_code,
        error=error_text,
        qq_msg_id=qq_msg_id,
        latency_ms=latency,
    )
    db.add(log)
    if ok:
        bot.message_sent = (bot.message_sent or 0) + 1
    await db.commit()
    await db.refresh(log)

    # 让所有开着这个机器人的会话页立刻看到这条（自己发的那条也会回来一次，前端按 key 去重）
    if ok:
        try:
            publish_outbound(
                bot.id,
                scene=payload.scene,
                target=payload.target,
                content=payload.content,
                status="success",
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("会话总线发布失败：%s", exc)

    return ChatSendOut(
        ok=ok,
        qq_msg_id=qq_msg_id,
        log_id=log.id,
        latency_ms=latency,
        error=error_text,
        mode_used=used if ok else None,
        passive=passive_used,
        attempts=attempts,
    )
