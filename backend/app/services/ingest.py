"""事件入库（Webhook 与 WebSocket 共用）。

两条接入通道最终都收敛到这里：同一条事件只会落一行 ``bot_events``，
所以不管机器人用哪种方式接入，下游的分发、日志、统计完全一致。
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.events import scene_of
from app.db.base import AsyncSessionLocal
from app.models.bot import Bot
from app.models.event import BotEvent, EventStatus
from app.services.chat_bus import publish_inbound

logger = logging.getLogger(__name__)


def event_scene(event_type: str) -> str:
    """场景判定统一走事件目录，避免两条通道判定不一致。"""
    return scene_of(event_type)


def _target_of_scene(scene: str, data: dict) -> str | None:
    """事件里的「会话标识」：群聊是 group_openid，单聊是用户 openid，频道是 channel_id。"""
    if scene == "group":
        return data.get("group_openid")
    if scene == "c2c":
        return (data.get("author") or {}).get("user_openid")
    return data.get("channel_id")


#: 与 models/event.py 的列宽保持一致。
#: QQ 的 `msg_id` 是 `ROBOT1.0_...` 这种长串（常见的就有 100+ 字符），偶尔会超过
#: varchar(120) —— 一超就是 asyncpg 的 "value too long for type character varying(120)"，
#: 整条回调变成 500、消息直接丢掉（用户看到的是「机器人不理我」）。
#: 所以入库前统一裁剪：宁可截断存不全，也不能让一条长 id 把整条消息搞没。
MAX_ID_LEN = 256


def _clip(value: object, limit: int = MAX_ID_LEN) -> str | None:
    if value is None:
        return None
    return str(value)[:limit]


def _event_id(payload: dict, raw: bytes) -> str:
    """优先用 QQ 给的事件 id，没有就按内容算稳定指纹。"""
    for key in ("id", "event_id"):
        value = payload.get(key)
        if value:
            return str(value)[:MAX_ID_LEN]
    digest = hashlib.sha256(raw).hexdigest()[:32]
    return f"{payload.get('t', 'unknown')}:{digest}"


#: compact 模式下保留的字段（排障够用，又不至于把整包 dou 写进库）
_COMPACT_KEYS = (
    "id",
    "event_id",
    "content",
    "group_openid",
    "channel_id",
    "guild_id",
    "timestamp",
    "member_openid",
)


def _raw_for_storage(data: dict, *, transport: str) -> str | None:
    """按 ``EVENT_RAW_MODE`` 决定 raw 列存什么。

    一个群一天几千条消息时，每条都存完整 payload（带 msg_seq、attachments、
    keyboard 等）会让这张最热的表写放大 3–10 倍，索引和备份都跟着变大。
    默认只存排障必需字段；要排某个具体事件时把 ``EVENT_RAW_MODE`` 改成 full。
    """
    mode = (settings.EVENT_RAW_MODE or "compact").strip().lower()
    if mode == "off":
        return None
    if mode == "full":
        return json.dumps(data, ensure_ascii=False)

    author = data.get("author") or {}
    compact = {key: data.get(key) for key in _COMPACT_KEYS if data.get(key) is not None}
    if author:
        compact["author"] = {
            key: author.get(key)
            for key in ("user_openid", "member_openid", "username", "id")
            if author.get(key) is not None
        }
    compact["_transport"] = transport
    return json.dumps(compact, ensure_ascii=False)


async def ingest_event(appid: str, payload: dict, *, transport: str = "webhook") -> int | None:
    """把一条平台推送落库，返回事件主键；重复事件返回 None。"""
    event_type = payload.get("t") or "UNKNOWN"
    data = payload.get("d")
    if not isinstance(data, dict):
        data = {}

    raw_obj = {"payload": payload, "transport": transport}
    raw = json.dumps(raw_obj, ensure_ascii=False).encode()
    event_id = _event_id(payload, raw)

    async with AsyncSessionLocal() as session:
        bot = (
            await session.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one_or_none()
        if bot is None:
            logger.warning("收到未知 appid 的推送：%s", appid)
            return None

        author = data.get("author") or {}
        event = BotEvent(
            bot_id=bot.id,
            event_id=event_id,
            event_type=event_type[:64],
            scene=event_scene(event_type),
            msg_id=_clip(data.get("id")),
            group_openid=_clip(data.get("group_openid")),
            user_openid=_clip(author.get("user_openid")),
            channel_id=_clip(data.get("channel_id")),
            author_name=_clip(author.get("username") or author.get("member_openid")),
            content=(data.get("content") or "")[: settings.EVENT_CONTENT_MAX_CHARS],
            raw=_raw_for_storage(data, transport=transport),
            status=EventStatus.RECEIVED.value,
        )
        session.add(event)

        bot.last_event_at = datetime.utcnow()
        if bot.status.value == "active":
            # 收到推送就说明通道是通的
            if transport == "webhook" and not bot.callback_verified:
                bot.callback_verified = True
                bot.callback_verified_at = datetime.utcnow()

        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            logger.info("重复事件已忽略：%s", event_id)
            return None

        await session.refresh(event)
        # 会话页正在看的话，别让它等下一次轮询（总线是内存扇出，失败不影响入库）
        try:
            publish_inbound(
                bot.id,
                scene=event.scene,
                target=_target_of_scene(event.scene, data),
                event_type=event_type,
                content=event.content,
                author=event.author_name,
                event_id=event.id,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("会话总线发布失败：%s", exc)
        return event.id
