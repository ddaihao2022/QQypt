"""消息分发管线。

一条 QQ 消息进来的处理顺序（命中即按配置决定是否继续）：

    关键词过滤 → 快捷回复 → 入站 HTTP API → 插件链 → 在线函数 → 发送回复

设计原则：
- **入口只负责收**：HTTP 回调在 3 秒内必须应答，所有业务处理都在后台任务里跑，
  自己开独立 DB 会话，绝不把请求期的会话跨任务传递。
- **每条回复只发一次**：同一 ``msg_id`` 的被动回复次数受 QQ 限制（默认 5 条），
  超了直接放弃并留痕，而不是让 QQ 侧报 400601。
- **可解释**：命中哪一层、回了什么、耗时多少，全部写进 ``bot_events``，
  用户在「消息记录」里能自己看清楚。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.core.events import is_replyable, scene_of, spec_of
from app.db.base import AsyncSessionLocal
from app.models.bot import Bot, BotStatus
from app.models.event import BotEvent, EventSource, EventStatus, MessageQuotaUsage
from app.db.upsert import bump_daily_usage
from app.models.keyword import FilterAction, KeywordFilter, KeywordReply, MatchType
from app.models.ops import GlobalFilter, MessageTail, SendLog, WelcomeMessage
from app.models.user import User
from app.models.webhook import WebhookForward
from app.services import plans as plan_service
from app.services import message_quota
from app.services.chat_bus import publish_outbound
from app.services.qq_api import QQApiError, QQBotApi

logger = logging.getLogger(__name__)

Scene = Literal["group", "c2c", "channel"]


# ---------------------------------------------------------------- 数据结构


@dataclass(slots=True)
class IncomingMessage:
    bot_id: int
    event_id: str
    event_type: str
    scene: Scene
    content: str = ""
    msg_id: str | None = None
    group_openid: str | None = None
    user_openid: str | None = None
    channel_id: str | None = None
    author_name: str | None = None
    raw: dict = field(default_factory=dict)


@dataclass(slots=True)
class Reply:
    """统一回复载体，屏蔽 QQ 各种消息类型的差异。

    kind 对应 msg_type：text=0、markdown=2、media=7、card=8、ark=3（频道场景）。
    """

    kind: Literal["text", "markdown", "ark", "media", "card"] = "text"
    content: str = ""
    markdown: dict | None = None
    ark: dict | None = None
    keyboard: dict | None = None
    media: dict | None = None
    card: dict | None = None
    # 引用回复：{"message_id": "..."}
    reference: dict | None = None

    def summary(self) -> str:
        if self.kind == "text":
            return self.content[:200]
        if self.kind == "markdown":
            return ((self.markdown or {}).get("content") or self.content)[:200]
        if self.kind == "card":
            data = (self.card or {}).get("content") or {}
            return f"[卡片] {data.get('title', '')}"[:200]
        if self.kind == "ark":
            return f"[ark] {json.dumps(self.ark, ensure_ascii=False)[:160]}"
        return "[media]"


# ---------------------------------------------------------------- 事件解析

_MENTION = re.compile(r"<@!?\d+>|<@!?[0-9a-zA-Z]+>")


def _clean_content(raw: str | None) -> str:
    """QQ 会保留 AT 前缀和前导空格，去掉后再做匹配。"""
    if not raw:
        return ""
    return _MENTION.sub("", raw).strip()


def build_event(bot: Bot, event_id: str, event_type: str, data: dict) -> IncomingMessage:
    """把任意 QQ 事件归一化成 IncomingMessage。

    开放平台的全部事件都要能被下游消费（转发 / 插件 / 在线函数），
    所以这里不再只认消息事件：字段按「哪类事件会带哪个字段」做并集提取，
    拿不到的留空。只有 ``replyable`` 的事件才提取正文并允许回复。
    """
    author = data.get("author") or {}
    spec = spec_of(event_type)
    replyable = bool(spec and spec.replyable)

    group_openid = data.get("group_openid")
    user_openid = (
        author.get("user_openid")
        or data.get("openid")
        or data.get("op_member_openid")
        or data.get("user_id")
        or author.get("id")
    )

    return IncomingMessage(
        bot_id=bot.id,
        event_id=event_id,
        event_type=event_type,
        scene=scene_of(event_type),
        content=_clean_content(data.get("content")) if replyable else "",
        msg_id=data.get("id") or data.get("message_id"),
        group_openid=group_openid,
        user_openid=user_openid,
        channel_id=data.get("channel_id"),
        author_name=(
            author.get("username")
            or author.get("member_openid")
            or author.get("id")
            or data.get("op_member_openid")
        ),
        raw=data,
    )


# ---------------------------------------------------------------- 发号（msg_seq）

_seq_counter: dict[tuple[int, str], int] = {}


def _next_seq(bot_id: int, msg_id: str | None) -> int:
    """同一 msg_id 的被动回复序号，QQ 要求从 1 开始递增。"""
    if not msg_id:
        return 1
    key = (bot_id, msg_id)
    current = _seq_counter.get(key, 0) + 1
    _seq_counter[key] = current
    if len(_seq_counter) > 50000:  # 防止长期运行内存膨胀
        _seq_counter.clear()
        _seq_counter[key] = current
    return current


def next_msg_seq(bot_id: int, msg_id: str | None) -> int:
    """给别的模块用的公开版本（会话页手动回复也要遵守递增规则）。"""
    return _next_seq(bot_id, msg_id)


# ---------------------------------------------------------------- 发送


async def deliver(bot: Bot, msg: IncomingMessage, reply: Reply) -> dict:
    """把 Reply 发回对应会话。"""
    api = QQBotApi(bot.bot_appid, decrypt_secret(bot.bot_secret))

    if msg.scene == "group":
        if not msg.group_openid:
            raise QQApiError(0, "缺少 group_openid，无法回复群消息")
        return await api.send_group_message(
            msg.group_openid,
            content=reply.content or None,
            markdown=reply.markdown,
            ark=reply.ark,
            keyboard=reply.keyboard,
            media=reply.media,
            card=reply.card,
            message_reference=reply.reference,
            msg_id=msg.msg_id,
            msg_seq=_next_seq(bot.id, msg.msg_id),
        )

    if msg.scene == "c2c":
        if not msg.user_openid:
            raise QQApiError(0, "缺少 user_openid，无法回复私聊消息")
        return await api.send_c2c_message(
            msg.user_openid,
            content=reply.content or None,
            markdown=reply.markdown,
            ark=reply.ark,
            keyboard=reply.keyboard,
            media=reply.media,
            card=reply.card,
            message_reference=reply.reference,
            msg_id=msg.msg_id,
            msg_seq=_next_seq(bot.id, msg.msg_id),
        )

    if not msg.channel_id:
        raise QQApiError(0, "缺少 channel_id，无法回复频道消息")
    return await api.send_channel_message(
        msg.channel_id,
        content=reply.content or None,
        ark=reply.ark,
        msg_id=msg.msg_id,
    )


# ---------------------------------------------------------------- 管线各层


async def apply_filters(
    session, bot_id: int, text: str, trace: list[str] | None = None
) -> tuple[bool, str]:
    """敏感词过滤。返回 (是否放行, 处理后的文本)。

    顺序是**先平台级、后机器人级**：平台词是兜底，用户自己配的词不能把它绕过去。
    ``trace`` 用于后台「规则测试」把判定过程回显给用户。
    """
    passed = True

    # 1) 平台级敏感词
    global_rows = (
        await session.execute(select(GlobalFilter).where(GlobalFilter.enabled.is_(True)))
    ).scalars().all()
    for row in global_rows:
        if not row.word or row.word not in text:
            continue
        if row.action == "replace" and row.replacement is not None:
            text = text.replace(row.word, row.replacement)
            if trace is not None:
                trace.append(f"命中平台敏感词「{row.word}」，已替换")
            continue
        if trace is not None:
            trace.append(f"命中平台敏感词「{row.word}」，整条消息被平台拦截")
        return False, text

    # 2) 机器人自己的词
    rows = (
        await session.execute(
            select(KeywordFilter).where(
                KeywordFilter.bot_id == bot_id, KeywordFilter.enabled.is_(True)
            )
        )
    ).scalars().all()

    for row in rows:
        if not row.word or row.word not in text:
            continue
        if row.action == FilterAction.BLOCK:
            if trace is not None:
                trace.append(f"命中屏蔽词「{row.word}」，整条消息丢弃")
            passed = False
            break
        text = text.replace(row.word, row.replacement or "***")
        if trace is not None:
            trace.append(f"命中屏蔽词「{row.word}」，已替换为「{row.replacement or '***'}」")

    if trace is not None and passed and not any("敏感词" in t or "屏蔽词" in t for t in trace):
        trace.append("未命中任何屏蔽词")
    return passed, text


def _scene_allowed(row: KeywordReply, scene: str) -> bool:
    scenes = (row.scenes or "").strip()
    if not scenes:
        return True
    return scene in [s.strip() for s in scenes.split(",") if s.strip()]


def _match(row: KeywordReply, text: str, scene: str) -> bool:
    keyword = row.keyword or ""
    mode = row.match_type or MatchType.EXACT

    if mode == MatchType.AT_ONLY:
        # 群聊里只要 AT 到机器人就回，不关心内容
        return scene == "group" or text == ""
    if not keyword:
        return False
    if mode == MatchType.EXACT:
        return text == keyword
    if mode == MatchType.FUZZY:
        return keyword in text
    if mode == MatchType.PREFIX:
        return text.startswith(keyword)
    if mode == MatchType.SUFFIX:
        return text.endswith(keyword)
    if mode == MatchType.REGEX:
        try:
            return re.search(keyword, text) is not None
        except re.error:
            logger.warning("机器人 %s 的正则非法：%s", row.bot_id, keyword)
            return False
    return False


def _to_reply(row: KeywordReply) -> Reply:
    """把规则翻译成统一的 Reply，富文本的附加参数放在 extra_json。"""
    try:
        extra = json.loads(row.extra_json or "{}")
    except (TypeError, ValueError):
        extra = {}

    kind = getattr(row.reply_kind, "value", None) or "text"
    if kind == "markdown":
        keyboard = extra.get("keyboard") or None
        return Reply(
            kind="markdown",
            content=row.reply,
            markdown={"content": row.reply},
            keyboard=keyboard,
        )
    if kind == "card":
        card = extra.get("card") or {"type": "tuwen", "content": {}}
        return Reply(kind="card", card=card, content=row.reply)
    if kind == "ark":
        return Reply(kind="ark", ark=extra.get("ark") or {}, content=row.reply)
    return Reply(kind="text", content=row.reply)


async def match_reply(
    session,
    bot_id: int,
    text: str,
    scene: str = "group",
    trace: list[str] | None = None,
) -> tuple[KeywordReply | None, Reply | None, str | None]:
    """按优先级找第一条命中的快捷回复。返回 (规则行, 待发 Reply, 场景备注)。"""
    rows = (
        await session.execute(
            select(KeywordReply)
            .where(KeywordReply.bot_id == bot_id, KeywordReply.enabled.is_(True))
            .order_by(KeywordReply.priority.desc(), KeywordReply.id.asc())
        )
    ).scalars().all()

    skipped_by_scene = 0
    for row in rows:
        if not _scene_allowed(row, scene):
            skipped_by_scene += 1
            if trace is not None:
                trace.append(f"规则「{row.keyword}」不适用于 {scene} 场景，跳过")
            continue
        if _match(row, text, scene):
            if trace is not None:
                trace.append(
                    f"命中规则「{row.keyword}」（{row.match_type.value}，优先级 {row.priority}）"
                )
            return row, _to_reply(row), None
        if trace is not None:
            trace.append(f"未命中「{row.keyword}」（{row.match_type.value}）")

    note = f"共 {len(rows)} 条规则，其中 {skipped_by_scene} 条因场景不匹配跳过" if rows else "没有配置快捷回复"
    if trace is not None:
        trace.append(note)
    return None, None, note


async def _inbound_http(session, bot: Bot, msg: IncomingMessage) -> Reply | None:
    """把消息转发到用户自己的 HTTP 接口，接口返回什么就回什么。"""
    forwards = (
        await session.execute(
            select(WebhookForward).where(
                WebhookForward.bot_id == bot.id, WebhookForward.enabled.is_(True)
            )
        )
    ).scalars().all()
    if not forwards:
        return None

    payload = {
        "event_type": msg.event_type,
        "scene": msg.scene,
        "content": msg.content,
        "msg_id": msg.msg_id,
        "group_openid": msg.group_openid,
        "user_openid": msg.user_openid,
        "channel_id": msg.channel_id,
        "author": msg.author_name,
        "bot_appid": bot.bot_appid,
    }

    import httpx

    for fwd in forwards:
        events = []
        if fwd.events:
            try:
                events = json.loads(fwd.events)
            except (TypeError, ValueError):
                events = []
        if events and msg.event_type not in events:
            continue

        try:
            async with httpx.AsyncClient(
                timeout=8.0, trust_env=settings.HTTP_TRUST_ENV
            ) as client:
                resp = await client.post(fwd.target_url, json=payload)
            fwd.success_count = (fwd.success_count or 0) + 1
            fwd.last_forward_at = datetime.utcnow()

            if resp.status_code >= 400 or not resp.content:
                continue
            body = resp.json()
            if isinstance(body, str):
                return Reply(kind="text", content=body)
            if isinstance(body, dict):
                if body.get("markdown"):
                    return Reply(kind="markdown", markdown=body["markdown"],
                                 keyboard=body.get("keyboard"))
                if body.get("ark"):
                    return Reply(kind="ark", ark=body["ark"])
                text = body.get("content") or body.get("reply")
                if text:
                    return Reply(kind="text", content=str(text))
        except Exception as exc:  # noqa: BLE001 - 转发失败不能影响主链路
            fwd.fail_count = (fwd.fail_count or 0) + 1
            logger.warning("转发到 %s 失败：%s", fwd.target_url, exc)

    return None


#: 流式分片之间的最小间隔（秒）。太快会让消息闪得看不清，也更容易撞限流
_STREAM_FLUSH_INTERVAL = 0.45
#: 一次回复最多发几片（含结束片）
_STREAM_MAX_FRAMES = 12


async def _stream_to_c2c(
    session, bot: Bot, msg: IncomingMessage, cfg
) -> str | None:
    """用官方 ``/v2/users/{openid}/stream_messages`` 把 AI 回复流式刷到单聊。

    **只有单聊能流式**：群消息发送接口明确写了「不支持流式参数」，
    所以群里永远走一次性发送。

    返回实际发出去的全文（没发返回 ``None``）——
    主流程要拿它写进 ``event.reply_summary``，否则「消息记录」里
    只能看到一句「（流式输出到单聊）」，等于没记。
    """
    from app.services import ai_gateway

    if msg.scene != "c2c" or not msg.user_openid:
        return None

    api = QQBotApi(bot.bot_appid, decrypt_secret(bot.bot_secret))
    seq = _next_seq(bot.id, msg.msg_id)

    # 首片不带 stream_msg_id，服务端在响应 id 里给；后续必须带着它
    state: dict[str, Any] = {"stream_id": None, "index": 0}

    async def flush(text: str, input_state: int) -> None:
        resp = await api.send_c2c_stream_message(
            msg.user_openid,
            content=text,
            index=state["index"],
            stream_msg_id=state["stream_id"],
            input_state=input_state,
            msg_id=msg.msg_id,
            msg_seq=seq,
        )
        if state["stream_id"] is None and isinstance(resp, dict):
            state["stream_id"] = resp.get("id")
        state["index"] += 1

    full = ""
    buffer = ""
    frames = 0
    last_flush = 0.0
    started = False

    try:
        async for kind, data in ai_gateway.stream_answer(session, bot, msg):
            if kind == "delta":
                buffer += str(data)
                full += str(data)
                now = time.monotonic()
                # 首帧立刻发（让用户马上看到反应），之后按间隔+字数节流
                if frames < _STREAM_MAX_FRAMES - 1 and (
                    frames == 0
                    or (now - last_flush >= _STREAM_FLUSH_INTERVAL and len(buffer) >= 12)
                ):
                    await flush(full, 1)
                    frames += 1
                    started = True
                    buffer = ""
                    last_flush = now

            elif kind == "done":
                # done 带回的是「清理过敏感词」的全文，用它收尾
                final = str(data[2]) if isinstance(data, tuple) and len(data) >= 3 else full
                await flush(final, 10)
                return final

            elif kind == "blocked":
                # 生成途中命中拦截词：用兜底话术整段覆盖（replace 模式会把前面的覆盖掉）
                blocked_text = (getattr(cfg, "blocked_text", None) or ai_gateway.BLOCKED_FALLBACK).strip()
                await flush(blocked_text, 10)
                return blocked_text

            elif kind == "fallback":
                # 额度不足 / 超日限：直接把兜底话术当作结束片
                await flush(str(data), 10)
                return str(data)

            elif kind == "error":
                if started:
                    tail = full or "抱歉，生成中断了。"
                    await flush(tail, 10)
                    return tail
                return None

            elif kind == "skip":
                return None

    except Exception as exc:  # noqa: BLE001 - 流一旦开始就必须收尾
        logger.warning("流式发送失败（bot=%s）：%s", bot.id, exc)
        if started:
            tail = full or "抱歉，生成中断了。"
            try:
                await flush(tail, 10)
                return tail
            except Exception:  # noqa: BLE001
                logger.warning("流式收尾也失败了（bot=%s）", bot.id)
        return None

    return full or None


async def _builtin_ai(session, bot: Bot, msg: IncomingMessage) -> Reply | None:
    """平台内置的 AI 对话（按 token 计费，不需要装插件）。

    位置在插件之前：内置能力是用户在机器人详情里**显式打开**的，
    开了就应该优先；而插件是被动安装的，排在后面当补充。
    如果用户既开了内置又装了同类聊天插件，会重复消耗额度 ——
    前端在开启时会提示卸载。
    """
    from app.services.ai_gateway import answer as ai_answer

    result = await ai_answer(session, bot, msg)
    if not result:
        return None

    kind, content = result
    if kind == "markdown":
        return Reply(kind="markdown", content=content, markdown={"content": content})
    return Reply(kind="text", content=content)


async def _plugins(session, bot: Bot, msg: IncomingMessage) -> Reply | None:
    """交给已安装插件依次处理，第一个给出回复的插件胜出。"""
    from app.services.plugin_runtime import run_plugin_chain

    return await run_plugin_chain(session, bot, msg)


async def _online_function(session, bot: Bot, msg: IncomingMessage) -> Reply | None:
    """用户上传的在线函数（沙箱内执行）。"""
    from app.services.code_sandbox import run_user_functions

    return await run_user_functions(session, bot, msg)


async def _custom_api(
    session, bot: Bot, msg: IncomingMessage
) -> tuple[list[Reply], object | None]:
    """自定义 API 规则：一次可能产出 0..N 条消息（前导 + 主回复 + 后续）。

    ``owner_only`` / ``c2c_owner_only`` 在 QQ 侧没有「主人」这个身份可查，
    这里落成场景限制：勾了就当「只在私聊里生效」，群里不触发。
    真要做主人白名单得再加字段，不能靠猜。
    """
    from app.services import custom_api as engine

    rule = await engine.find_rule(session, bot.id, msg, msg.content or "")
    if rule is None:
        return [], None

    if rule.owner_only and msg.scene != "c2c":
        return [], None
    if rule.c2c_owner_only and msg.scene != "c2c":
        return [], None

    result = await engine.run_rule(rule, bot, msg, text=msg.content or "")

    rule.run_count = (rule.run_count or 0) + 1
    rule.last_error = (result.error or "")[:500] or None

    if result.error and not result.replies:
        logger.info("自定义 API 规则 %s 失败：%s", rule.id, result.error)
        return [], rule

    replies: list[Reply] = []
    if result.before:
        replies.append(Reply(kind="text", content=result.before))
    replies.extend(engine.to_replies(rule, result.replies, msg))
    if result.after:
        replies.append(Reply(kind="text", content=result.after))
    return replies, rule


# ---------------------------------------------------------------- 消息尾巴


def _tail_kinds_match(kinds: str | None, kind: str) -> bool:
    if not kinds:
        return kind in ("text", "markdown")
    return kind in [k.strip() for k in kinds.split(",") if k.strip()]


async def apply_tail(session, bot: Bot, reply: Reply) -> Reply:
    """给回复拼接消息尾巴。

    只处理 text / markdown —— 卡片和媒体没有可拼接的文本位。
    """
    if reply.kind not in ("text", "markdown"):
        return reply

    row = (
        await session.execute(
            select(MessageTail)
            .where(MessageTail.bot_id == bot.id, MessageTail.enabled.is_(True))
            .order_by(MessageTail.id.asc())
        )
    ).scalars().first()
    if row is None or not row.content or not _tail_kinds_match(row.kinds, reply.kind):
        return reply

    sep = row.separator if row.separator is not None else "\n\n"
    if reply.kind == "text":
        body = reply.content or ""
        reply.content = f"{row.content}{sep}{body}" if row.position == "prepend" else f"{body}{sep}{row.content}"
    else:
        body = (reply.markdown or {}).get("content") or reply.content or ""
        merged = f"{row.content}{sep}{body}" if row.position == "prepend" else f"{body}{sep}{row.content}"
        reply.markdown = {**(reply.markdown or {}), "content": merged}
        reply.content = merged
    return reply


# ---------------------------------------------------------------- 欢迎语


def _scenes_allowed(scenes: str | None, scene: str) -> bool:
    text = (scenes or "").strip()
    if not text:
        return True
    return scene in [s.strip() for s in text.split(",") if s.strip()]


async def match_welcome(session, bot: Bot, msg: IncomingMessage) -> Reply | None:
    """命中欢迎语规则就返回要发的内容（入群、加好友这类事件用）。"""
    rows = (
        await session.execute(
            select(WelcomeMessage).where(
                WelcomeMessage.bot_id == bot.id, WelcomeMessage.enabled.is_(True)
            )
        )
    ).scalars().all()
    if not rows:
        return None

    for row in rows:
        try:
            triggers = json.loads(row.trigger_events or "[]")
        except (TypeError, ValueError):
            triggers = []
        if msg.event_type not in triggers:
            continue
        if not _scenes_allowed(row.scenes, msg.scene):
            continue

        if row.group_whitelist:
            try:
                allowed_groups = json.loads(row.group_whitelist)
            except (TypeError, ValueError):
                allowed_groups = []
            if allowed_groups and msg.group_openid not in allowed_groups:
                continue

        try:
            extra = json.loads(row.extra_json or "{}")
        except (TypeError, ValueError):
            extra = {}

        kind = row.kind or "text"
        if kind == "markdown":
            reply = Reply(
                kind="markdown",
                content=row.content,
                markdown={"content": row.content},
                keyboard=extra.get("keyboard"),
            )
        elif kind == "card":
            reply = Reply(
                kind="card",
                card=extra.get("card") or {"type": "tuwen", "content": {}},
                content=row.content,
            )
        else:
            reply = Reply(kind="text", content=row.content)

        row.trigger_count = (row.trigger_count or 0) + 1
        return reply

    return None


# ---------------------------------------------------------------- 发送日志

_KIND_TO_MSG_TYPE = {"text": 0, "markdown": 2, "ark": 3, "media": 7, "card": 8}


async def log_send(
    session,
    bot: Bot,
    msg: IncomingMessage,
    reply: Reply,
    *,
    result: dict | None = None,
    error: Exception | None = None,
    latency_ms: int | None = None,
) -> None:
    """每次往 QQ 发消息都留一条痕迹（由调用方统一 commit）。"""
    if msg.scene == "group":
        target = msg.group_openid
    elif msg.scene == "c2c":
        target = msg.user_openid
    else:
        target = msg.channel_id

    qq_msg_id = result.get("id") if isinstance(result, dict) else None
    status = "success" if error is None else "failed"

    session.add(
        SendLog(
            bot_id=bot.id,
            # QQ 的 event_id / msg_id / openid 都是 `ROBOT1.0_...` 长串（常见 100+ 字符）。
            # 列宽是 256，这里再裁一次：写日志失败不该把一条已经发出去的消息变成异常。
            event_id=(msg.event_id or "")[:256] or None,
            scene=msg.scene,
            target=(target or "")[:256] or None,
            kind=reply.kind,
            msg_type=_KIND_TO_MSG_TYPE.get(reply.kind, 0),
            content=reply.summary()[:2000],
            passive=bool(msg.msg_id),
            msg_seq=_seq_counter.get((bot.id, msg.msg_id or "")),
            status=status,
            error_code=getattr(error, "code", None),
            error=None if error is None else str(getattr(error, "message", error))[:500],
            qq_msg_id=(qq_msg_id or "")[:256] or None,
            latency_ms=latency_ms,
        )
    )

    # 会话页实时刷新：这条是机器人发出去的，推给正在看的人
    try:
        publish_outbound(
            bot.id,
            scene=msg.scene,
            target=target,
            content=reply.summary(),
            status=status,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("会话总线发布失败：%s", exc)


# ---------------------------------------------------------------- 订阅过滤


def _subscribed(bot: Bot, event_type: str) -> bool:
    """``subscribed_events`` 为空表示「全部事件都要」。"""
    raw = getattr(bot, "subscribed_events", None)
    if not raw:
        return True
    try:
        allowed = json.loads(raw)
    except (TypeError, ValueError):
        return True
    if not isinstance(allowed, list) or not allowed:
        return True
    return event_type in allowed


# ---------------------------------------------------------------- 统计


#: 不回复的原因写清楚，别只给一个「跳过」
NO_REPLY_HINTS = {
    "GROUP_MESSAGE_CREATE": "群消息未 @ 机器人（官方规则下不回复），仅做记录",
    "GROUP_ADD_ROBOT": "机器人入群事件，只有配了欢迎语才会回复",
    "FRIEND_ADD": "加好友事件，只有配了欢迎语才会回复",
    "C2C_MESSAGE_CREATE": "私聊消息，未命中任何回复规则",
    "AT_MESSAGE_CREATE": "被 @ 的消息，但未命中快捷回复 / API 规则 / 插件",
}


def _no_reply_hint(event_type: str, replyable: bool) -> str:
    if not replyable:
        return NO_REPLY_HINTS.get(event_type, f"{event_type} 属于通知类事件，不走回复链路")
    return "没有命中快捷回复 / API 规则 / 插件，事件只记录不回复"


async def _maybe_warn_plan(session, bot: Bot, sent: int, allowance: int, plan_name: str) -> None:
    """套餐额度将尽 / 用尽时给机主发一封邮件。

    只在 ``sent == 预警线`` 和 ``sent == allowance`` 这两个整数点发；
    ``sent`` 每次 +1，所以同一阈值在一个月度周期里只会命中一次。
    """
    from app.services import plan_mail

    level = plan_mail.level_for(sent, allowance)
    if level is None:
        return
    if level == "warn" and sent != plan_mail.warn_line(allowance):
        return
    if level == "exhausted" and sent != allowance:
        return

    user = await session.get(User, bot.user_id)
    if user is None or not (user.email or "").strip():
        return
    payload = plan_mail.build_payload(
        email=user.email,
        username=user.username,
        plan_name=plan_name,
        sent=sent,
        allowance=allowance,
        level=level,
    )
    asyncio.create_task(plan_mail.notify_plan(payload))


async def _maybe_warn_quota(session, bot: Bot, used: int, quota: int) -> None:
    """跨过预警线 / 正好用尽时给机主发一封邮件。

    只在这两个整数点发：``used == warn_line`` 与 ``used == quota``。
    因为 quota_used 每次只 +1，同一阈值在一个周期内只可能命中一次，天然去重。
    """
    from app.services import quota_mail

    level = quota_mail.level_for(used, quota)
    if level is None:
        return
    if level == "warn" and used != quota_mail.warn_line(quota):
        return
    if level == "exhausted" and used != quota:
        return

    user = await session.get(User, bot.user_id)
    if user is None or not (user.email or "").strip():
        return
    payload = quota_mail.build_payload(bot, user, used, quota, level)
    # 独立协程：发信最多 15 秒，不能挂在消息处理链路上
    asyncio.create_task(quota_mail.notify_quota(payload))


async def _bump_usage(session, bot_id: int, *, received: bool = False, sent: bool = False) -> None:
    """按天累计收发量。

    必须是原子 upsert：并发事件同时到达时，「先查后插」会撞唯一约束
    ``uq_quota_bot_day``（PostgreSQL 上尤其明显）。
    """
    day = datetime.utcnow().strftime("%Y-%m-%d")
    await bump_daily_usage(session, bot_id, day, received=received, sent=sent)


# ---------------------------------------------------------------- 主入口


async def handle_event(event_pk: int) -> None:
    """后台任务入口：任何异常都要把事件「落定」，不能让它永远停在 received。

    背景：以前 ``handle_event`` 没有兜底，``deliver()`` 抛出 QQApiError 之外的异常
    （网络拒绝、代理 TLS 失败、JSON 解析冲突……）会直接冒到后台任务，
    事件状态就停在 ``received``——用户看到「消息进来了但没处理」，日志里也只有一行 ASGI 报错。
    现在兜住、写清原因，并且不影响后面的事件。
    """
    try:
        await _dispatch_event(event_pk)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 后台任务必须有兜底
        logger.exception("处理事件失败（pk=%s），已标记为 failed", event_pk)
        try:
            async with AsyncSessionLocal() as session:
                event = await session.get(BotEvent, event_pk)
                if event is not None and event.status == EventStatus.RECEIVED.value:
                    event.status = EventStatus.FAILED.value
                    event.error = f"[dispatch] {type(exc).__name__}: {exc}"[:1000]
                    event.processed_at = datetime.utcnow()
                    await session.commit()
        except Exception:  # noqa: BLE001 - 连兜底都失败就只留日志
            logger.exception("标记事件失败时又出错（pk=%s）", event_pk)


async def _dispatch_event(event_pk: int) -> None:
    """后台任务：处理一条已入库的事件。"""
    started = time.perf_counter()

    async with AsyncSessionLocal() as session:
        event = await session.get(BotEvent, event_pk)
        if event is None:
            return
        bot = await session.get(Bot, event.bot_id)
        if bot is None:
            if event.status == EventStatus.RECEIVED.value:
                event.status = EventStatus.FAILED.value
                event.error = "机器人不存在"
                await session.commit()
            return

        if bot.status != BotStatus.ACTIVE:
            event.status = EventStatus.SKIPPED.value
            event.error = f"机器人状态为 {bot.status.value}，不处理消息"
            await session.commit()
            return

        # 用户只勾了部分事件时，其余事件只入库供查阅，不进管线
        if not _subscribed(bot, event.event_type):
            event.status = EventStatus.SKIPPED.value
            event.error = "该事件类型未订阅"
            event.processed_at = datetime.utcnow()
            await session.commit()
            return

        msg = build_event(bot, event.event_id, event.event_type, json.loads(event.raw or "{}"))
        replyable = is_replyable(event.event_type)

        await _bump_usage(session, bot.id, received=True)
        # 收到就算「收」，但**不计费**：付费口径只看发送（见 services/plans.py）
        bot.message_received = (bot.message_received or 0) + 1
        try:
            await plan_service.bump_received(session, bot.user_id)
        except Exception as exc:  # noqa: BLE001 - 统计失败不影响处理
            logger.warning("记录收信统计失败：%s", exc)

        # 1) 敏感词过滤：只对「能回复的消息」有意义
        if replyable:
            passed, text = await apply_filters(session, bot.id, msg.content)
            if not passed:
                event.status = EventStatus.BLOCKED.value
                event.source = EventSource.NONE.value
                event.error = "命中敏感词过滤，已拦截，未回复"
                event.processed_at = datetime.utcnow()
                await session.commit()
                return
            msg.content = text

        # 2) 逐层尝试
        reply: Reply | None = None
        replies: list[Reply] = []
        api_rule = None
        source: EventSource = EventSource.NONE
        hit_row = None

        try:
            # 欢迎语优先：入群、加好友这类事件不会走到下面的消息规则
            reply = await match_welcome(session, bot, msg)
            if reply is not None:
                source = EventSource.WELCOME

            if reply is None and replyable:
                hit_row, reply, _ = await match_reply(
                    session, bot.id, msg.content, msg.scene
                )
                if reply:
                    source = EventSource.QUICK_REPLY

            # 自定义 API 规则：可能一次给多条（前导 + 主回复 + 后续）
            if reply is None:
                replies, api_rule = await _custom_api(session, bot, msg)
                if replies:
                    source = EventSource.CUSTOM_API

            if reply is None and not replies:
                reply = await _inbound_http(session, bot, msg)
                if reply:
                    source = EventSource.INBOUND_API
            # 内置 AI 对话：比插件优先（用户在机器人详情里显式打开的才算数）
            if reply is None and not replies:
                from app.services import ai_gateway as _ai

                ai_cfg = await _ai.load_config(session, bot.id)
                if (
                    ai_cfg is not None
                    and ai_cfg.enabled
                    # auto / c2c 都走流式分支；分支内部还会再判一次 scene == c2c，
                    # 群聊自然落到下面的「一次性发送」。
                    and (ai_cfg.stream_mode or "auto") in ("auto", "c2c")
                ):
                    # 流式一旦开始往回吐字就退不回来了，所以额度在**开流之前**扣。
                    # 两池一次只扣一个（专属 → 账户），见 services/message_quota.py
                    ok_stream, stream_pool, stream_reason = await message_quota.charge_send(
                        session, bot, 1
                    )
                    if not ok_stream:
                        event.status = EventStatus.SKIPPED.value
                        event.error = stream_reason
                        event.processed_at = datetime.utcnow()
                        event.latency_ms = int(
                            (time.perf_counter() - started) * 1000
                        )
                        await session.commit()
                        return

                    streamed_text = await _stream_to_c2c(session, bot, msg, ai_cfg)
                    if streamed_text:
                        # 流式是「一条消息 + 多个分片」，消息额度只算 1 条
                        allowance, _plan_name = await plan_service.allowance_of(
                            session, bot.user_id
                        )
                        # 流式是「一条消息 + 多个分片」，消息额度只算 1 条。
                        # 由付费额度付的那单只计量不拦（与一次性发送保持同一口径）
                        await plan_service.consume_send(
                            session,
                            bot.user_id,
                            allowance,
                            1,
                            enforce=stream_pool == message_quota.POOL_UNLIMITED,
                        )
                        await _bump_usage(session, bot.id, sent=True)
                        bot.message_sent = (bot.message_sent or 0) + 1
                        if stream_pool == message_quota.POOL_BOT:
                            await _maybe_warn_quota(
                                session, bot, int(bot.quota_used or 0), int(bot.quota or 0)
                            )

                        event.status = EventStatus.PROCESSED.value
                        event.source = EventSource.AI_CHAT.value
                        # 记真实内容：审计要能看出机器人到底说了什么，
                        # 只写「（流式输出到单聊）」等于没留痕
                        event.reply_summary = streamed_text[:2000]
                        event.processed_at = datetime.utcnow()
                        event.latency_ms = int(
                            (time.perf_counter() - started) * 1000
                        )
                        await session.commit()
                        return

                    # 一个字都没吐出来：把刚扣的额度还回原池，别让用户白掉
                    await message_quota.refund_send(session, bot, stream_pool, 1)

                reply = await _builtin_ai(session, bot, msg)
                if reply:
                    source = EventSource.AI_CHAT
            if reply is None and not replies:
                reply = await _plugins(session, bot, msg)
                if reply:
                    source = EventSource.PLUGIN
            if reply is None and not replies:
                reply = await _online_function(session, bot, msg)
                if reply:
                    source = EventSource.ONLINE_FUNCTION
        except Exception as exc:  # noqa: BLE001
            logger.exception("分发 %s 出错", event.event_id)
            event.status = EventStatus.FAILED.value
            event.error = str(exc)[:500]
            event.processed_at = datetime.utcnow()
            event.latency_ms = int((time.perf_counter() - started) * 1000)
            await session.commit()
            return

        if reply is not None:
            replies = [reply]

        if not replies:
            event.status = EventStatus.SKIPPED.value
            event.source = EventSource.NONE.value
            event.error = _no_reply_hint(event.event_type, replyable)
            event.processed_at = datetime.utcnow()
            event.latency_ms = int((time.perf_counter() - started) * 1000)
            await session.commit()
            return

        # 3) 发送（被动回复次数受 QQ 限制）
        seq = _seq_counter.get((bot.id, msg.msg_id or ""), 0)
        if msg.msg_id and seq >= settings.PASSIVE_REPLY_LIMIT:
            event.status = EventStatus.SKIPPED.value
            event.error = f"已超过单条消息 {settings.PASSIVE_REPLY_LIMIT} 次被动回复上限"
            event.processed_at = datetime.utcnow()
            await session.commit()
            return

        # 拼接消息尾巴（只对 text / markdown 生效，卡片与媒体跳过）。
        # 一条规则发多条时只给主回复拼，避免尾巴糊满屏
        try:
            replies[0] = await apply_tail(session, bot, replies[0])
        except Exception as exc:  # noqa: BLE001
            logger.warning("拼接消息尾巴失败：%s", exc)

        # 计费：只算发送。两个额度池一次只扣一个（机器人专属 → 账户共享），
        # 见 services/message_quota.py；套餐月额度在这之后单独计量。
        send_n = len(replies)
        # 「这单是不是买的额度在付」：买的额度（专属池里花钱的那部分 / 账户共享池）
        # 用尽前先看清楚，决定套餐闸是拦还是只计量。
        paid_before = (
            message_quota.purchased_remaining(bot) > 0
            or await message_quota.balance_of(session, bot.user_id) > 0
        )
        allowed, quota_pool, quota_reason = await message_quota.charge_send(
            session, bot, send_n
        )
        if not allowed:
            event.status = EventStatus.SKIPPED.value
            event.error = quota_reason
            event.processed_at = datetime.utcnow()
            await session.commit()
            return

        # 用户口径「买了额度包就能继续发」：这单由付费额度付 → 套餐额度只计量不拦
        paid_by_pack = paid_before and quota_pool in (
            message_quota.POOL_BOT,
            message_quota.POOL_ACCOUNT,
        )

        allowance, plan_name = await plan_service.allowance_of(session, bot.user_id)
        plan_ok, month_sent = await plan_service.consume_send(
            session, bot.user_id, allowance, send_n, enforce=not paid_by_pack
        )
        if not plan_ok and settings.QUOTA_ENFORCE:
            # 套餐额度拦下来时，把刚才扣的消息额度还回原池：
            # 这条消息最终没发出去，额度不该算用户的
            await message_quota.refund_send(session, bot, quota_pool, send_n)
            event.status = EventStatus.SKIPPED.value
            event.error = (
                f"{plan_name}本周期发送额度已用完（{month_sent}/{allowance}）："
                "购买额度包（商城）或升级套餐后自动恢复"
            )
            event.processed_at = datetime.utcnow()
            await session.commit()
            return

        if plan_ok and allowance > 0:
            await _maybe_warn_plan(session, bot, month_sent, allowance, plan_name)

        sent_count = 0
        for idx, item in enumerate(replies):
            send_started = time.perf_counter()
            try:
                send_result = await deliver(bot, msg, item)
            except QQApiError as exc:
                # 发失败也要把「命中哪一层」记下来，否则用户看不出规则到底有没有生效
                await log_send(
                    session,
                    bot,
                    msg,
                    item,
                    error=exc,
                    latency_ms=int((time.perf_counter() - send_started) * 1000),
                )
                if idx == 0:
                    # 主回复都没发出去 = 这条消息对用户毫无价值，把刚扣的额度还回去
                    await message_quota.refund_send(session, bot, quota_pool, send_n)
                    event.status = EventStatus.FAILED.value
                    event.source = source.value
                    event.reply_summary = item.summary()
                    event.error = f"[{exc.code}] {exc.message}"
                    event.processed_at = datetime.utcnow()
                    event.latency_ms = int((time.perf_counter() - started) * 1000)
                    await session.commit()
                    return
                # 后续消息失败不影响主结论，继续发后面的
                continue

            await log_send(
                session,
                bot,
                msg,
                item,
                result=send_result,
                latency_ms=int((time.perf_counter() - send_started) * 1000),
            )
            sent_count += 1

            # 主回复的「N 秒后撤回」：只有自定义 API 规则会配这个
            recall = getattr(api_rule, "recall_seconds", 0) or 0
            if idx == 0 and recall > 0:
                from app.services import custom_api as engine

                asyncio.create_task(
                    engine.schedule_recall(bot, msg, (send_result or {}).get("id"), recall)
                )

        if hit_row is not None:
            hit_row.trigger_count = (hit_row.trigger_count or 0) + 1

        bot.message_sent = (bot.message_sent or 0) + sent_count
        # 额度在 charge_send 里已经整笔扣过（专属池自增 / 账户池自减），这里不再累加。
        # 但「只算真正发出去的」这条老口径要保住：发失败的条数按原池退回。
        if sent_count < send_n:
            await message_quota.refund_send(
                session, bot, quota_pool, send_n - sent_count
            )
        if quota_pool == message_quota.POOL_BOT:
            await _maybe_warn_quota(
                session, bot, int(bot.quota_used or 0), int(bot.quota or 0)
            )
        for _ in range(sent_count):
            await _bump_usage(session, bot.id, sent=True)

        event.status = EventStatus.PROCESSED.value
        event.source = source.value
        event.reply_summary = " | ".join(r.summary() for r in replies)[:2000]
        event.processed_at = datetime.utcnow()
        event.latency_ms = int((time.perf_counter() - started) * 1000)
        await session.commit()
