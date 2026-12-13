"""极验 v4（行为验证）服务端校验。

前端拿到 ``lot_number / captcha_output / pass_token / gen_time`` 后一起提交，
这里用**私钥**算 ``sign_token`` 再去极验二次校验 —— 只靠前端校验等于没校验。

官方文档要点：
- 二次校验地址 ``https://gcaptcha4.geetest.com/validate?captcha_id=...``
- ``sign_token = HMAC-SHA256(lot_number, captcha_key)``（十六进制小写）
- 返回体 ``result == "success"`` 才算通过，``reason`` 给失败原因

失败策略：**宁可拒绝也不放行**。极验接口超时/报错时返回 False，
否则攻击者只要把极验打挂就能绕过验证。
"""
from __future__ import annotations

import hashlib
import hmac
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

REQUIRED_FIELDS = ("lot_number", "captcha_output", "pass_token", "gen_time")


def enabled() -> bool:
    return settings.captcha_enabled


def public_config() -> dict:
    """给前端的公开配置（只有 captcha_id，私钥绝不下发）。"""
    return {
        "enabled": enabled(),
        "captcha_id": settings.GEE_CAPTCHA_ID if enabled() else "",
        # 前端加载不出极验脚本时，可以退化成「邮箱验证码 + 频率限制」
        "fallback": bool(settings.CAPTCHA_FALLBACK),
    }


def _sign_token(lot_number: str) -> str:
    return hmac.new(
        settings.GEE_CAPTCHA_KEY.encode("utf-8"),
        lot_number.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


async def verify(payload: dict | None, *, ip: str | None = None) -> tuple[bool, str]:
    """校验一次前端验证结果。未启用时直接通过。"""
    if not enabled():
        return True, "disabled"

    if not isinstance(payload, dict):
        return False, "缺少验证码参数"

    # 客户端明确声明「极验脚本加载不出来」，且后台允许降级：
    # 交给邮箱验证码 + 发码频率限制兜底（注册/找回密码本来就要邮箱验证）
    if payload.get("fallback") and settings.CAPTCHA_FALLBACK:
        logger.warning("极验不可用，按 fallback 放行（ip=%s）；请尽快把公网域名加入极验授权", ip)
        return True, "fallback"

    missing = [key for key in REQUIRED_FIELDS if not str(payload.get(key) or "").strip()]
    if missing:
        return False, f"验证码参数不完整（缺 {', '.join(missing)}）"

    lot_number = str(payload["lot_number"]).strip()
    data = {
        "lot_number": lot_number,
        "captcha_output": str(payload["captcha_output"]),
        "pass_token": str(payload["pass_token"]),
        "gen_time": str(payload["gen_time"]),
        "sign_token": _sign_token(lot_number),
    }

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(6.0, connect=3.0),
            trust_env=settings.HTTP_TRUST_ENV,
        ) as client:
            resp = await client.post(
                settings.GEE_CAPTCHA_API,
                params={"captcha_id": settings.GEE_CAPTCHA_ID},
                data=data,
            )
        body = resp.json() if resp.content else {}
    except Exception as exc:  # noqa: BLE001 - 极验不可用时宁可拒绝
        logger.warning("极验校验请求失败（ip=%s）：%s", ip, exc)
        return False, "验证码服务暂时不可用，请稍后重试"

    result = str(body.get("result") or "").lower()
    reason = str(body.get("reason") or body.get("msg") or "").strip()
    if result == "success":
        return True, "ok"

    logger.info("极验校验未通过（ip=%s）：%s", ip, reason or body)
    return False, reason or "验证未通过，请重试"
