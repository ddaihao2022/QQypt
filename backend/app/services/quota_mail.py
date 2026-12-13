"""配额预警邮件：用到 90% 提醒一次，用尽再提醒一次。

为什么不用额外去重表
--------------------
``quota_used`` 是「收到一条 +1」的整数，所以 ``used + 1 == 阈值`` 这个条件
在一次生命周期里只会成立一次，天然去重；不用存「今天提醒过没有」。
配额被后台调大后，阈值跟着变，又能在新的阈值上各提醒一次——正是想要的行为。

和交易通知一样：发信放独立协程，失败只写日志，绝不拖慢事件处理。
"""
from __future__ import annotations

import logging
import math

from app.core.config import settings
from app.models.bot import Bot
from app.models.user import User
from app.services import mail_templates, mailer

logger = logging.getLogger(__name__)


def _site_url() -> str:
    base = (settings.FRONTEND_BASE_URL or settings.PUBLIC_BASE_URL or "").strip()
    return base.rstrip("/")


def warn_line(quota: int) -> int:
    """预警线：默认 90%，至少 1 条。"""
    percent = max(1, min(100, int(settings.QUOTA_WARN_PERCENT or 90)))
    return max(1, min(quota, math.ceil(quota * percent / 100)))


def level_for(used: int, quota: int) -> str | None:
    """这一条用量该发哪种提醒；不该发就返回 None。"""
    if quota <= 0:
        return None
    if used >= quota:
        return "exhausted"
    if used >= warn_line(quota):
        return "warn"
    return None


def build_payload(bot: Bot, user: User, used: int, quota: int, level: str) -> dict:
    return {
        "email": (user.email or "").strip(),
        "username": user.username,
        "bot_name": bot.bot_name or bot.bot_appid,
        "used": int(used),
        "quota": int(quota),
        "level": level,
        "bot_id": bot.id,
    }


async def notify_quota(payload: dict) -> bool:
    """发一封配额提醒；没有邮箱 / SMTP 未配置就安静跳过。"""
    if not payload:
        return False
    email = (payload.get("email") or "").strip()
    if not email:
        logger.debug("机主没有邮箱，跳过配额提醒（bot=%s）", payload.get("bot_id"))
        return False
    if not mailer.smtp_configured():
        logger.debug("SMTP 未配置，跳过配额提醒（bot=%s）", payload.get("bot_id"))
        return False

    try:
        mail = mail_templates.render_quota_email(
            app=settings.APP_NAME,
            username=payload.get("username") or "用户",
            bot_name=payload.get("bot_name") or "机器人",
            used=int(payload.get("used") or 0),
            quota=int(payload.get("quota") or 0),
            level=payload.get("level") or "warn",
            site_url=_site_url(),
        )
        ok, reason = await mailer.send_mail(email, mail.subject, mail.text, mail.html)
        if ok:
            logger.info(
                "配额提醒已发送：bot=%s %s/%s → %s",
                payload.get("bot_id"),
                payload.get("used"),
                payload.get("quota"),
                email,
            )
        else:
            logger.warning("配额提醒未发出（bot=%s）：%s", payload.get("bot_id"), reason)
        return ok
    except Exception as exc:  # noqa: BLE001 - 提醒失败不能影响消息处理
        logger.warning("配额提醒异常（bot=%s）：%s", payload.get("bot_id"), exc)
        return False
