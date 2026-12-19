"""AI 人工接管：需要人工时通知飞书机器人和/或邮箱，并返回接管话术。

触发方式（机器人级开关 + 至少一个通知渠道）：
1. 用户消息命中显式转人工关键词（默认内置，可在机器人 AI 配置覆盖）；
2. AI 判断需要人工：系统提示追加一条判断规则，模型在输出中写 ``[[NEED_HUMAN]]``；
   或模型回答明显在让用户联系人工（兜底短语）。

设计要点：
- 通知是后台任务：飞书 HTTP / SMTP 再慢也不能拖慢用户收到接管提示；
- 通知内容含用户原问题、AI 草稿（仅供人工参考，**不会发给用户**）、原因、会话直达链接；
- 飞书使用「自定义机器人 webhook」，可选签名校验；webhook 与签名密钥落库前 AES-GCM 加密；
- 通知失败只记 warning（不打印 webhook token/签名密钥），不影响接管话术送达用户；
- AI 自己标记需要人工时，不把 AI 草稿发给用户，也不写入回答缓存，避免错误自动回复。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import re
import time
from datetime import datetime
from urllib.parse import urlencode, urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.models.ai_chat import AIHandoffConfig
from app.services import mailer
from app.services.http_pool import get_http_client

logger = logging.getLogger(__name__)

HANDOFF_MARKER = "[[NEED_HUMAN]]"
DEFAULT_REPLY_TEXT = "这个问题需要人工同事进一步处理，我已经帮您转给人工，请稍等。"
DEFAULT_KEYWORDS = (
    "转人工", "转接人工", "人工客服", "人工服务", "人工处理", "人工坐席",
    "找人工", "要人工", "真人客服", "联系真人",
    "投诉", "退款", "我要退款", "申请退款", "退钱", "赔偿", "起诉", "律师", "报警",
    "被骗", "账号被盗", "盗号", "封号", "解封", "申诉",
)
#: 模型没有输出标记但明显在把问题推给人工时的兜底短语
AI_HANDOFF_HINTS = (
    "建议您联系人工", "建议联系人工", "请联系人工客服", "需要人工客服",
    "转接人工", "由人工客服为您处理", "请咨询人工客服", "建议您咨询人工",
)
_MARKER_RE = re.compile(r"\[{1,2}\s*NEED_HUMAN\s*\]{1,2}", re.IGNORECASE)
_KEYWORD_SPLIT_RE = re.compile(r"[,，;；\n\r]+")
_EMAIL_SPLIT_RE = re.compile(r"[,，;；\s]+")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_FEISHU_HOSTS = {"open.feishu.cn", "open.larksuite.com"}
_BACKGROUND_TASKS: set[asyncio.Task] = set()
_LAST_NOTIFIED: dict[str, float] = {}
NOTIFY_COOLDOWN_SECONDS = 300.0


# ---------------------------------------------------------------- 配置与判定


async def load_config(session: AsyncSession, bot_id: int) -> AIHandoffConfig | None:
    return (
        await session.execute(
            select(AIHandoffConfig).where(AIHandoffConfig.bot_id == bot_id)
        )
    ).scalar_one_or_none()


def keywords_of(cfg: AIHandoffConfig | None) -> list[str]:
    if cfg is None:
        return []
    raw = (cfg.keywords or "").strip()
    parts = [p.strip() for p in _KEYWORD_SPLIT_RE.split(raw) if p.strip()]
    source = parts if parts else list(DEFAULT_KEYWORDS)
    return list(dict.fromkeys(item.lower() for item in source if item.strip()))


def match_keyword(cfg: AIHandoffConfig | None, text: str) -> str | None:
    """返回命中的转人工关键词（小写）；未启用/未命中返回 None。"""
    if cfg is None or not cfg.enabled:
        return None
    normalized = re.sub(r"\s+", "", (text or "").lower())
    if not normalized:
        return None
    for keyword in keywords_of(cfg):
        if keyword and keyword in normalized:
            return keyword
    return None


def prompt_instruction(cfg: AIHandoffConfig | None) -> str:
    """开启 AI 判断时附加到系统提示末尾的规则；未启用返回空串。"""
    if cfg is None or not cfg.enabled or not cfg.ai_detect_enabled:
        return ""
    return (
        "\n\n### 人工接管判断\n"
        "如果用户的问题涉及投诉、纠纷、退款、赔偿、法律风险，账号封禁/被盗申诉，"
        "或属于你无法根据资料与能力可靠回答的个性化问题，或用户明确要求人工，"
        "或你认为需要人工同事进一步处理，请不要编造答案或擅自承诺；"
        f"只给出一句简短的转人工说明，并另起一行输出标记 {HANDOFF_MARKER}。\n"
        "如果问题可以正常、可靠地回答，绝对不要输出该标记。"
    )


def extract_marker(text: str) -> tuple[str, bool]:
    """剥离 AI 输出中的需求人工标记，返回 ``(清理后文本, 是否需要人工)``。"""
    raw = str(text or "")
    found = bool(_MARKER_RE.search(raw))
    cleaned = _MARKER_RE.sub("", raw)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned).strip()
    return cleaned, found


def suggests_human(text: str) -> bool:
    raw = str(text or "")
    return any(hint in raw for hint in AI_HANDOFF_HINTS)


def should_handoff_ai(cfg: AIHandoffConfig | None, raw: str) -> tuple[str, bool, str]:
    """统一解析 AI 原始输出：返回 ``(清理后文本, 是否需人工, 原因)``。"""
    if cfg is None or not cfg.enabled or not cfg.ai_detect_enabled:
        return str(raw or ""), False, ""
    cleaned, marked = extract_marker(raw)
    if marked:
        return cleaned, True, "ai_marker"
    if suggests_human(cleaned):
        return cleaned, True, "ai_hint"
    return cleaned, False, ""


# ---------------------------------------------------------------- 渠道校验与规范化


def normalize_webhook(value: str | None) -> str:
    url = (value or "").strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in _FEISHU_HOSTS:
        raise ValueError("飞书机器人 webhook 必须是 https://open.feishu.cn 或 https://open.larksuite.com 的地址")
    if not parsed.path.startswith("/open-apis/bot/v2/hook/"):
        raise ValueError("飞书机器人 webhook 地址格式不正确")
    return url


def parse_emails(raw: str | None) -> list[str]:
    parts = [p.strip() for p in _EMAIL_SPLIT_RE.split(raw or "") if p.strip()]
    out: list[str] = []
    for item in parts:
        if not _EMAIL_RE.fullmatch(item):
            raise ValueError(f"邮箱格式不正确：{item[:80]}")
        if item.lower() not in [x.lower() for x in out]:
            out.append(item)
    if len(out) > 20:
        raise ValueError("通知邮箱最多 20 个")
    return out


def webhook_hint(stored: str) -> str:
    if not stored:
        return ""
    try:
        url = decrypt_secret(stored)
        parsed = urlparse(url)
        token = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        tail = token[-4:] if len(token) >= 4 else token
        return f"{parsed.hostname or 'feishu'}/…{tail}"
    except Exception:  # noqa: BLE001
        return "已配置"


def status_payload(cfg: AIHandoffConfig | None) -> dict:
    return {
        "enabled": bool(cfg.enabled) if cfg else False,
        "feishu_configured": bool(cfg and cfg.feishu_webhook_encrypted),
        "feishu_webhook_hint": webhook_hint(cfg.feishu_webhook_encrypted if cfg else ""),
        "feishu_secret_configured": bool(cfg and cfg.feishu_secret_encrypted),
        "emails": (cfg.emails if cfg else "") or "",
        "keywords": (cfg.keywords if cfg else "") or "",
        "default_keywords": "，".join(DEFAULT_KEYWORDS),
        "ai_detect_enabled": bool(cfg.ai_detect_enabled) if cfg else True,
        "reply_text": (cfg.reply_text if cfg else "") or DEFAULT_REPLY_TEXT,
        "default_reply_text": DEFAULT_REPLY_TEXT,
        "smtp_configured": mailer.smtp_configured(),
    }


# ---------------------------------------------------------------- 通知投递


def _scene_label(scene: str) -> str:
    return {"group": "群聊", "c2c": "私聊", "channel": "频道"}.get(scene or "", scene or "会话")


def _reason_label(reason: str, keyword: str = "") -> str:
    if reason == "keyword":
        return f"用户明确要求人工/命中关键词「{keyword}」"
    if reason == "ai_marker":
        return "AI 判断需要人工进一步处理"
    if reason == "ai_hint":
        return "AI 回答倾向于转人工"
    if reason == "test":
        return "测试通知"
    return reason or "需要人工"


def _target_of(msg) -> str:
    if msg.scene == "group":
        return getattr(msg, "group_openid", None) or ""
    if msg.scene == "channel":
        return getattr(msg, "channel_id", None) or ""
    return getattr(msg, "user_openid", None) or ""


def conversation_link(bot_id: int, scene: str, target: str) -> str:
    base = (settings.FRONTEND_BASE_URL or settings.PUBLIC_BASE_URL or "").strip().rstrip("/")
    query = urlencode({"bot_id": bot_id, "scene": scene, "target": target})
    return f"{base}/chat?{query}"


def build_notification_text(
    *,
    bot_name: str,
    scene: str,
    target: str,
    author: str,
    question: str,
    draft: str,
    reason: str,
    keyword: str,
    link: str,
) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "【QBot 人工接管通知】",
        f"机器人：{bot_name}",
        f"会话：{_scene_label(scene)} · {target}",
        f"用户：{author or '未知'}",
        f"原因：{_reason_label(reason, keyword)}",
        f"时间：{now}",
        "",
        "用户消息：",
        (question or "").strip()[:1500] or "（空）",
        "",
    ]
    if draft:
        lines += [
            "AI 草稿（仅供人工参考，未发给用户）：",
            draft.strip()[:1200],
            "",
        ]
    else:
        lines += ["AI 草稿：未调用 AI（用户明确要求人工）", ""]
    lines += ["请打开 QBot 会话页手动回复：", link]
    return "\n".join(lines)


def feishu_signature(secret: str, timestamp: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), b"", hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


async def send_feishu(webhook: str, secret: str, text: str) -> tuple[bool, str]:
    try:
        url = normalize_webhook(webhook)
    except ValueError as exc:
        return False, str(exc)
    payload: dict = {"msg_type": "text", "content": {"text": text}}
    if secret:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = feishu_signature(secret, ts)
    try:
        resp = await get_http_client().post(
            url, json=payload, headers={"Content-Type": "application/json"}, timeout=8.0
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("飞书人工接管通知发送异常：%s", type(exc).__name__)
        return False, f"飞书请求异常：{type(exc).__name__}"
    if resp.status_code >= 400:
        logger.warning("飞书人工接管通知 HTTP %s", resp.status_code)
        return False, f"飞书返回 HTTP {resp.status_code}"
    try:
        body = resp.json()
    except ValueError:
        body = {}
    code = body.get("code", body.get("StatusCode")) if isinstance(body, dict) else None
    if code not in (None, 0):
        msg = str(body.get("msg") or body.get("StatusMessage") or "飞书返回错误")[:120]
        logger.warning("飞书人工接管通知业务失败 code=%s", code)
        return False, f"飞书返回错误：{msg}"
    return True, "飞书通知已发送"


async def deliver_notification(payload: dict) -> list[dict]:
    """实际投递到配置的渠道（飞书、邮件），返回每个渠道的结果；测试可直接 await。"""
    results: list[dict] = []
    text = payload.get("text") or ""
    webhook = payload.get("feishu_webhook") or ""
    if webhook:
        ok, message = await send_feishu(webhook, payload.get("feishu_secret") or "", text)
        results.append({"channel": "feishu", "ok": ok, "message": message})
    emails: list[str] = payload.get("emails") or []
    if emails:
        subject = f"【QBot 人工接管】{payload.get('bot_name') or '机器人'} · {_reason_label(payload.get('reason') or '')}"
        ok, message = await mailer.send_mail(", ".join(emails), subject, text)
        results.append({"channel": "email", "ok": ok, "message": message})
    return results


async def _deliver_background(payload: dict) -> None:
    try:
        results = await deliver_notification(payload)
        failed = [f"{r['channel']}:{r['message']}" for r in results if not r.get("ok")]
        if failed:
            logger.warning("人工接管通知部分失败（bot=%s）：%s", payload.get("bot_id"), "；".join(failed)[:300])
    except Exception as exc:  # noqa: BLE001 - 后台任务不能抛未处理异常
        logger.warning("人工接管后台通知异常（bot=%s）：%s", payload.get("bot_id"), type(exc).__name__)


def schedule_notification(payload: dict) -> None:
    """把投递放到后台任务，避免 SMTP/飞书网络耗时阻塞回复用户。"""
    if not payload.get("feishu_webhook") and not payload.get("emails"):
        return
    dedupe_key = str(payload.get("dedupe_key") or "")
    if dedupe_key:
        now = time.monotonic()
        last = _LAST_NOTIFIED.get(dedupe_key)
        if last is not None and now - last < NOTIFY_COOLDOWN_SECONDS:
            logger.info("人工接管通知冷却中，跳过重复通知（bot=%s）", payload.get("bot_id"))
            return
        if len(_LAST_NOTIFIED) > 2000:
            cutoff = now - NOTIFY_COOLDOWN_SECONDS
            for key in [k for k, at in _LAST_NOTIFIED.items() if at < cutoff]:
                _LAST_NOTIFIED.pop(key, None)
        _LAST_NOTIFIED[dedupe_key] = now
    try:
        task = asyncio.get_running_loop().create_task(_deliver_background(payload))
    except RuntimeError:
        logger.warning("人工接管通知无运行中的事件循环，已跳过（bot=%s）", payload.get("bot_id"))
        return
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


def _snapshot_payload(cfg: AIHandoffConfig, bot, msg, question: str, draft: str, reason: str, keyword: str) -> dict:
    bot_name = str(
        getattr(bot, "remark", None) or getattr(bot, "bot_name", None) or getattr(bot, "name", None) or f"机器人 {bot.id}"
    )
    scene = getattr(msg, "scene", "") or ""
    target = _target_of(msg) or "unknown"
    author = str(getattr(msg, "author_name", None) or getattr(msg, "user_openid", None) or "未知")
    link = conversation_link(int(bot.id), scene, target)
    text = build_notification_text(
        bot_name=bot_name,
        scene=scene,
        target=target,
        author=author,
        question=question,
        draft=draft,
        reason=reason,
        keyword=keyword,
        link=link,
    )
    try:
        webhook = decrypt_secret(cfg.feishu_webhook_encrypted) if cfg.feishu_webhook_encrypted else ""
        secret = decrypt_secret(cfg.feishu_secret_encrypted) if cfg.feishu_secret_encrypted else ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("人工接管通知解密失败（bot=%s）：%s", bot.id, type(exc).__name__)
        webhook, secret = "", ""
    try:
        emails = parse_emails(cfg.emails)
    except ValueError:
        emails = []
    return {
        "bot_id": int(bot.id),
        "bot_name": bot_name,
        "reason": reason,
        "keyword": keyword,
        "text": text,
        "link": link,
        "dedupe_key": f"{int(bot.id)}:{scene}:{target}",
        "feishu_webhook": webhook,
        "feishu_secret": secret,
        "emails": emails,
    }


def reply_text_of(cfg: AIHandoffConfig | None) -> str:
    return ((cfg.reply_text if cfg else "") or DEFAULT_REPLY_TEXT).strip()[:500] or DEFAULT_REPLY_TEXT


async def trigger_handoff(
    session: AsyncSession,
    bot,
    msg,
    cfg: AIHandoffConfig | None,
    *,
    question: str,
    draft: str,
    reason: str,
    keyword: str = "",
) -> str:
    """通知人工（后台）并返回发给用户的接管话术。调用方保证 cfg.enabled 且已配置渠道。"""
    reply = reply_text_of(cfg)
    if cfg is None or not cfg.enabled:
        return reply
    payload = _snapshot_payload(cfg, bot, msg, question, draft, reason, keyword)
    schedule_notification(payload)
    logger.info(
        "机器人 %s 触发人工接管：reason=%s keyword=%s scene=%s channels=%s",
        bot.id,
        reason,
        keyword,
        getattr(msg, "scene", ""),
        ",".join(
            ch for ch, present in (("feishu", bool(payload["feishu_webhook"])), ("email", bool(payload["emails"]))) if present
        )
        or "none",
    )
    return reply


def config_has_channel(cfg: AIHandoffConfig | None) -> bool:
    return bool(cfg and (cfg.feishu_webhook_encrypted or (cfg.emails or "").strip()))


async def build_test_payload(bot, cfg: AIHandoffConfig) -> dict:
    """构造测试通知 payload（给配置页「发送测试通知」）。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    bot_name = str(getattr(bot, "remark", None) or getattr(bot, "bot_name", None) or f"机器人 {bot.id}")
    link = conversation_link(int(bot.id), "c2c", "示例会话")
    text = (
        "【QBot 人工接管测试通知】\n"
        f"机器人：{bot_name}\n"
        f"时间：{now}\n\n"
        "这是一条测试通知：当 AI 判断需要人工回复，或用户明确要求人工时，"
        "QBot 会把用户消息、AI 草稿和会话链接发到这里。\n"
        "本通知为测试，无需回复。"
    )
    try:
        webhook = decrypt_secret(cfg.feishu_webhook_encrypted) if cfg.feishu_webhook_encrypted else ""
        secret = decrypt_secret(cfg.feishu_secret_encrypted) if cfg.feishu_secret_encrypted else ""
    except Exception:  # noqa: BLE001
        webhook, secret = "", ""
    try:
        emails = parse_emails(cfg.emails)
    except ValueError:
        emails = []
    return {
        "bot_id": int(bot.id),
        "bot_name": bot_name,
        "reason": "test",
        "keyword": "",
        "text": text,
        "link": link,
        "dedupe_key": "",
        "feishu_webhook": webhook,
        "feishu_secret": secret,
        "emails": emails,
    }
