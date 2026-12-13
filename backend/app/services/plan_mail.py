"""套餐额度提醒（将尽 / 用尽）。

和 ``quota_mail``（机器人级额度）分开：这里算的是**账号月度发送额度**，
文案、按钮（升级/续费）、去重阈值都不一样，混在一起容易改错。

去重思路相同：``sent`` 每次只 +1，所以 ``sent == 预警线`` 与 ``sent == allowance``
在一次月度周期里各只命中一次，不需要额外的「今天提醒过没有」表。
"""
from __future__ import annotations

import logging
import math

from app.core.config import settings
from app.services import mail_templates, mailer

logger = logging.getLogger(__name__)


def _site_url() -> str:
    base = (settings.FRONTEND_BASE_URL or settings.PUBLIC_BASE_URL or "").strip()
    return base.rstrip("/")


def warn_line(allowance: int) -> int:
    percent = max(1, min(100, int(settings.QUOTA_WARN_PERCENT or 90)))
    return max(1, min(allowance, math.ceil(allowance * percent / 100)))


def level_for(sent: int, allowance: int) -> str | None:
    """这一条用量该发哪种提醒；allowance<=0（不限）永远不发。"""
    if allowance <= 0:
        return None
    if sent >= allowance:
        return "exhausted"
    if sent >= warn_line(allowance):
        return "warn"
    return None


def build_payload(
    *, email: str, username: str, plan_name: str, sent: int, allowance: int, level: str
) -> dict:
    return {
        "email": (email or "").strip(),
        "username": username,
        "plan_name": plan_name,
        "sent": int(sent),
        "allowance": int(allowance),
        "level": level,
    }


async def notify_plan(payload: dict) -> bool:
    """发一封套餐额度提醒；没有邮箱 / SMTP 未配置就安静跳过。"""
    if not payload:
        return False
    email = (payload.get("email") or "").strip()
    if not email:
        return False
    if not mailer.smtp_configured():
        logger.debug("SMTP 未配置，跳过套餐额度提醒")
        return False

    try:
        mail = mail_templates.render_plan_quota_email(
            app=settings.APP_NAME,
            username=payload.get("username") or "用户",
            plan_name=payload.get("plan_name") or "套餐",
            sent=int(payload.get("sent") or 0),
            allowance=int(payload.get("allowance") or 0),
            level=payload.get("level") or "warn",
            site_url=_site_url(),
        )
        ok, reason = await mailer.send_mail(email, mail.subject, mail.text, mail.html)
        if ok:
            logger.info(
                "套餐额度提醒已发送：%s %s/%s → %s",
                payload.get("plan_name"),
                payload.get("sent"),
                payload.get("allowance"),
                email,
            )
        else:
            logger.warning("套餐额度提醒未发出：%s", reason)
        return ok
    except Exception as exc:  # noqa: BLE001 - 提醒失败不能影响消息发送
        logger.warning("套餐额度提醒异常：%s", exc)
        return False
