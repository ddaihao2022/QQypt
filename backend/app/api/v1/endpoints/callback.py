"""QQ 机器人 Webhook 回调入口。

一个平台托管 N 个机器人，但 QQ 要求每个机器人各自配置一个回调地址，
所以路径里带 appid：``POST /api/v1/cb/{appid}``。

三条硬要求（做错了 QQ 侧会直接判回调不可用）：
- 必须在 **3 秒内**返回 200，业务处理一律扔后台；
- ``op == 13`` 是回调地址校验，要回 Ed25519 签名（seed 由 secret 循环填充而来）；
- 真实推送要校验 ``X-Signature-Ed25519``（签名对象是 timestamp + raw body）。

另：官方只允许回调地址用 **80 / 443 / 8080 / 8443** 端口，
平台如果跑在别的端口上，前面必须有一层反代。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.db.base import AsyncSessionLocal
from app.models.bot import Bot
from app.services.dispatcher import handle_event
from app.services.ingest import ingest_event
from app.services.qq_api import Ed25519Signer

logger = logging.getLogger(__name__)
router = APIRouter()

ALLOWED_CALLBACK_PORTS = (80, 443, 8080, 8443)


def callback_url(appid: str) -> str:
    """给用户填到 QQ 开放平台后台的回调地址。"""
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    return f"{base}{settings.CALLBACK_PATH}/{appid}"


def callback_port_ok() -> tuple[bool, str]:
    """回调地址端口是否符合官方要求。"""
    from urllib.parse import urlparse

    parsed = urlparse(settings.PUBLIC_BASE_URL)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if parsed.scheme != "https":
        return False, "回调地址必须是 HTTPS"
    if port not in ALLOWED_CALLBACK_PORTS:
        return False, f"端口 {port} 不被支持，只能是 {ALLOWED_CALLBACK_PORTS}"
    return True, "ok"


#: 这些地址技术上合规，但 QQ 的服务器访问不到
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "0.0.0.0", "::1", ""}


def callback_check() -> tuple[bool, str]:
    """这个回调地址填到 QQ 后台到底能不能用。

    比 ``callback_port_ok`` 多判一条「是否本机地址」——这是最容易踩的坑：
    本地开发时 PUBLIC_BASE_URL 是 http://127.0.0.1:8000，界面照样把地址显示出来，
    用户复制到 QQ 后台，保存时必然报「签名校验不通」（QQ 根本连不到你本机）。

    返回 ``(是否可用, 给用户看的说明)``。
    """
    from urllib.parse import urlparse

    parsed = urlparse(settings.PUBLIC_BASE_URL)

    if parsed.scheme != "https":
        return False, (
            f"当前是 {parsed.scheme or '未知协议'}，QQ 只接受 HTTPS。"
            "请在服务器上配好证书，并把 PUBLIC_BASE_URL 改成 https://你的域名"
        )

    port = parsed.port or 443
    if port not in ALLOWED_CALLBACK_PORTS:
        return False, f"端口 {port} 不被支持，只能是 80 / 443 / 8080 / 8443"

    if (parsed.hostname or "") in _LOCAL_HOSTS:
        return False, (
            "当前是本机地址（127.0.0.1），QQ 的服务器访问不到。"
            "要把 PUBLIC_BASE_URL 改成公网 HTTPS 域名并重启后端；"
            "或者改用 WebSocket 通道，不需要公网回调"
        )

    return True, "ok"


async def _verify_signature(request: Request, appid: str, raw: bytes) -> tuple[bool, str]:
    if not settings.VERIFY_WEBHOOK_SIGNATURE:
        return True, "disabled"

    signature = request.headers.get("X-Signature-Ed25519", "")
    timestamp = request.headers.get("X-Signature-Timestamp", "")
    if not signature or not timestamp:
        return False, "缺少签名头"

    async with AsyncSessionLocal() as session:
        bot = (
            await session.execute(select(Bot).where(Bot.bot_appid == appid))
        ).scalar_one_or_none()
        if bot is None:
            return False, "机器人不存在"
        secret = decrypt_secret(bot.bot_secret)

    try:
        signer = Ed25519Signer(secret)
    except ValueError as exc:
        return False, str(exc)

    return (True, "ok") if signer.verify_push(signature, timestamp, raw) else (False, "签名不匹配")


async def _handle(request: Request, background: BackgroundTasks, appid: str) -> JSONResponse:
    raw = await request.body()

    try:
        payload = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return JSONResponse({"detail": "invalid json"}, status_code=400)

    # ---- 回调地址校验：回 Ed25519 签名 ----
    if payload.get("op") == 13:
        body = payload.get("d") or {}
        plain_token = body.get("plain_token") or ""
        event_ts = body.get("event_ts") or ""

        async with AsyncSessionLocal() as session:
            bot = (
                await session.execute(select(Bot).where(Bot.bot_appid == appid))
            ).scalar_one_or_none()
            if bot is None:
                return JSONResponse({"detail": "unknown appid"}, status_code=404)

            try:
                signer = Ed25519Signer(decrypt_secret(bot.bot_secret))
            except ValueError as exc:
                logger.error("回调校验失败（appid=%s）：%s", appid, exc)
                return JSONResponse({"detail": str(exc)}, status_code=500)

            # QQ 保存回调地址时发 op=13，能完成签名应答就代表回调地址已打通。
            # callback_verified 必须在这里置真：只靠后续真实消息事件的话，
            # 用户不主动发消息就永远显示「回调未验证」。
            if not bot.callback_verified:
                bot.callback_verified = True
                bot.callback_verified_at = datetime.utcnow()
                await session.commit()

        return JSONResponse(signer.sign_callback_auth(plain_token, event_ts))

    # ---- 真实事件推送 ----
    ok, reason = await _verify_signature(request, appid, raw)
    if not ok:
        logger.warning("签名校验未通过（appid=%s）：%s", appid, reason)
        return JSONResponse({"detail": reason}, status_code=401)

    # 入库失败也**必须**回 200：QQ 的硬要求是 3 秒内应答，收到 5xx 会重试、
    # 重试几次还失败就把这条消息彻底丢掉 —— 用户侧看到的就是「机器人不理我」。
    # 所以这里吞异常、留全栈，让 QQ 认为投递成功（已经丢了就别再喂重试风暴）。
    try:
        event_pk = await ingest_event(appid, payload, transport="webhook")
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "事件入库失败（appid=%s, t=%s, id=%s）：%s",
            appid,
            payload.get("t"),
            payload.get("id"),
            exc,
        )
        event_pk = None

    if event_pk is not None:
        background.add_task(handle_event, event_pk)

    # op 12 是官方文档里 HTTP 回调的应答格式
    return JSONResponse({"op": 12, "d": {}})


@router.post("/{appid}")
async def receive(request: Request, background: BackgroundTasks, appid: str):
    return await _handle(request, background, appid)


@router.get("/{appid}")
async def probe(appid: str):
    """浏览器直接打开时给个提示，方便确认回调地址是否配对。"""
    ok, hint = callback_port_ok()
    return {
        "ok": ok,
        "appid": appid,
        "callback_url": callback_url(appid),
        "note": "这是 QQ 机器人回调地址，只接受 POST 推送",
        "port_check": hint,
    }
