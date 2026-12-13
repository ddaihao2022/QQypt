"""快捷添加机器人：把「开放平台那边要做的四件事」摊成一条向导。

为什么需要这个接口而不是前端硬拼
--------------------------------
1. **出口 IP**：QQ 开放平台的 IP 白名单要填平台的出口 IP，这个只有服务端知道
   （``PUBLIC_IP``，部署时写进 .env）；前端拿不到也不能瞎猜。
2. **回调地址**：必须与后端 ``CALLBACK_PATH`` 一致，模板只从这一处取。
3. **凭据校验**：AppSecret 对不对只有调 QQ 的 ``/users/@me`` 才知道，
   而且要把 QQ 的原始错误码带回去（100007 / 100016 这些是用户搜索的钥匙）。
4. **回调连通性**：光填了地址不算通，要看有没有真的收到过 QQ 的推送。

关于「扫码登录 QQ 开放平台」
---------------------------
开放平台没有给第三方「代管应用配置」的接口，扫码只能登自己的后台。
所以这里把扫码做成**可插拔**：配了 QQ 互联（``QQCONNECT_APPID/APPKEY``）就给出授权地址，
没配就明确告诉前端「走手动填 AppID + Secret」，绝不假装能一键改开放平台。
"""
from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1.endpoints.bots import _owned_bot
from app.api.v1.endpoints.callback import callback_check
from app.api.v1.endpoints.callback import callback_url as build_callback_url
from app.core.config import settings
from app.db.base import get_db
from app.models.bot import Bot
from app.models.event import BotEvent
from app.models.user import User
from app.services.qq_api import verify_credentials

logger = logging.getLogger(__name__)
router = APIRouter()

#: 向导步骤：前端按这个渲染，文案只维护一份
STEPS = [
    {
        "key": "login",
        "title": "扫码登录",
        "hint": "QQ 账号授权，或直接填 AppID",
    },
    {
        "key": "choose",
        "title": "选择机器人",
        "hint": "填要接入的 AppID",
    },
    {
        "key": "secret",
        "title": "重置密钥",
        "hint": "拿 AppSecret，旧的可重置",
    },
    {
        "key": "bind",
        "title": "添加到平台",
        "hint": "校验通过后建库",
    },
    {
        "key": "callback",
        "title": "配置接入",
        "hint": "回调地址 + IP 白名单",
    },
    {
        "key": "done",
        "title": "完成",
        "hint": "确认回调已经打通",
    },
]


class VerifyIn(BaseModel):
    appid: str = Field(..., min_length=4, max_length=64)
    secret: str = Field(..., min_length=8, max_length=200)


@router.get("/overview")
async def overview(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """向导首屏：回调模板、出口 IP、扫码能力、每一步该干什么。"""
    callback_ok, callback_hint = callback_check()
    qq_connect = bool(settings.QQCONNECT_APPID and settings.QQCONNECT_APPKEY)
    redirect = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/v1/quickstart/qq/callback"
    authorize_url = ""
    if qq_connect:
        authorize_url = (
            "https://graph.qq.com/oauth2.0/authorize"
            f"?response_type=code&client_id={quote(settings.QQCONNECT_APPID)}"
            f"&redirect_uri={quote(redirect, safe='')}&state=quickstart&scope=get_user_info"
        )

    owned = int(
        (
            await db.execute(select(func.count(Bot.id)).where(Bot.user_id == current_user.id))
        ).scalar_one()
        or 0
    )

    return {
        "steps": STEPS,
        "callback": {
            "pattern": build_callback_url("{appid}"),
            "ok": callback_ok,
            "hint": callback_hint,
        },
        "egress_ip": settings.PUBLIC_IP.strip(),
        "qq_connect": {
            "enabled": qq_connect,
            "authorize_url": authorize_url,
            # 说明为什么扫码不能「一键改开放平台配置」
            "note": (
                "扫码只用于登录本站账号；QQ 开放平台没有对外开放「代管应用配置」的接口，"
                "密钥重置与白名单仍需你本人在开放平台操作。"
            ),
        },
        "open_platform": {
            "home": "https://q.qq.com/",
            "steps": [
                "登录 QQ 开放平台 → 机器人 → 选中你的机器人",
                "「开发设置」里复制 AppID，必要时重置 AppSecret（旧密钥会立即失效）",
                "把「回调地址」填成上面那条 https 地址",
                "如果页面提示 IP 白名单，把平台出口 IP 加进去",
            ],
        },
        "counts": {"bots": owned},
    }


@router.post("/verify")
async def verify(
    payload: VerifyIn,
    current_user: User = Depends(get_current_user),
):
    """校验 AppID + AppSecret 是否可用（同时带回机器人昵称与头像）。"""
    result = await verify_credentials(payload.appid.strip(), payload.secret.strip())
    if result.get("ok"):
        bot = result.get("bot") or {}
        return {
            "ok": True,
            "name": bot.get("name") or payload.appid,
            "avatar": bot.get("avatar") or "",
            "message": f"凭据有效，机器人：{bot.get('name') or payload.appid}",
        }
    return {
        "ok": False,
        "name": "",
        "avatar": "",
        "message": result.get("error") or "凭据校验失败",
        "tips": [
            "确认复制完整，前后不要带空格",
            "AppSecret 重置后旧值会立刻失效，请用最新那个",
            "如果提示 IP 不在白名单，先把平台出口 IP 加进去",
        ],
    }


@router.get("/check")
async def check(
    bot_id: int = Query(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """回调连通性：有没有真的收到过 QQ 的推送。"""
    bot = await _owned_bot(bot_id, current_user, db)
    recent = int(
        (
            await db.execute(
                select(func.count(BotEvent.id)).where(BotEvent.bot_id == bot.id)
            )
        ).scalar_one()
        or 0
    )
    verified = bool(bot.callback_verified)
    if verified and recent:
        state, advice = "ok", "回调已验证，并且收到过 QQ 推送，链路是通的"
    elif verified:
        state, advice = "verified", "回调已经通过 QQ 的校验，等第一条消息进来即可"
    elif recent:
        state, advice = "partial", "收到过推送但还没完成校验，检查回调地址是否与平台一致"
    else:
        state, advice = "pending", "还没收到 QQ 的推送：确认回调地址已保存，并在群里 @ 机器人一次"
    return {
        "state": state,
        "advice": advice,
        "callback_verified": verified,
        "events": recent,
        "last_event_at": bot.last_event_at,
        "transport": getattr(bot, "transport", "webhook") or "webhook",
    }
