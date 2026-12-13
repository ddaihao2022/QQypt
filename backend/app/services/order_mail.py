"""交易通知邮件：充值到账 / 支付成功。

为什么单独一个 service
--------------------
账务路径（``_mark_paid_and_fulfill``）里不该掺发信逻辑：
- 回调要求**快速**回 ``success``，SMTP 一次最多 15 秒，串进去会被网关当成超时重推；
- 发信失败绝不能影响订单状态。

所以这里只做两件事：
1. ``build_payload()``：在会话还活着时把要展示的字段**拷成普通 dict**（不能把 ORM 对象带出去）；
2. ``notify_paid()``：独立协程，重新取配置、渲染模板、发信，失败只写日志。

调用方 commit 之后再 ``asyncio.create_task(notify_paid(payload))``。
"""
from __future__ import annotations

import logging
from datetime import datetime

from app.core.config import settings
from app.models.billing import Order
from app.models.user import User
from app.services import mail_templates
from app.services import mailer

logger = logging.getLogger(__name__)


def _site_url() -> str:
    base = (settings.FRONTEND_BASE_URL or settings.PUBLIC_BASE_URL or "").strip()
    return base.rstrip("/")


def build_payload(order: Order, user: User, balance_after: float | None) -> dict:
    """把订单/用户里要用的字段拷出来，避免会话关闭后 ORM 对象失效。"""
    paid_at = order.paid_at or order.fulfilled_at or datetime.utcnow()
    return {
        "email": (user.email or "").strip(),
        "username": user.username,
        "kind": order.kind,
        "title": order.title or "",
        "amount": round(float(order.final_amount or 0), 2),
        "order_no": order.order_no,
        "balance_after": None if balance_after is None else round(float(balance_after), 2),
        "channel": (order.channel or order.provider or "").strip(),
        "paid_at": paid_at.strftime("%Y-%m-%d %H:%M"),
        "note": (order.note or "").strip(),
    }


async def notify_paid(payload: dict) -> bool:
    """发一封交易通知。没有邮箱 / 没配 SMTP / 金额为 0 都安静跳过。"""
    if not payload:
        return False
    if float(payload.get("amount") or 0) <= 0:
        return False
    email = (payload.get("email") or "").strip()
    if not email:
        logger.debug("用户没有邮箱，跳过交易通知（%s）", payload.get("order_no"))
        return False
    if not mailer.smtp_configured():
        logger.debug("SMTP 未配置，跳过交易通知（%s）", payload.get("order_no"))
        return False

    try:
        mail = mail_templates.render_paid_email(
            app=settings.APP_NAME,
            username=payload.get("username") or "用户",
            kind=payload.get("kind") or "recharge",
            title=payload.get("title") or "订单",
            amount=float(payload.get("amount") or 0),
            order_no=payload.get("order_no") or "",
            balance_after=payload.get("balance_after"),
            channel=payload.get("channel") or "",
            paid_at=payload.get("paid_at") or "",
            note=payload.get("note") or "",
            site_url=_site_url(),
        )
        ok, reason = await mailer.send_mail(email, mail.subject, mail.text, mail.html)
        if ok:
            logger.info("交易通知已发送：%s → %s", payload.get("order_no"), email)
        else:
            logger.warning(
                "交易通知未发出（%s）：%s", payload.get("order_no"), reason
            )
        return ok
    except Exception as exc:  # noqa: BLE001 - 通知失败不能影响订单
        logger.warning("交易通知异常（%s）：%s", payload.get("order_no"), exc)
        return False
