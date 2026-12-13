"""邮件发送（纯文本 + HTML 双版本）。

只用标准库 ``smtplib``（不引入新依赖），同步调用丢进 ``asyncio.to_thread``，
避免阻塞事件循环。

约定：**永不抛异常**。调用方拿 ``(ok, reason)`` 自己决定要不要提示用户。

为什么同时发 text 和 html
-------------------------
* 老客户端 / 纯文本模式只认 text；
* 其余客户端显示 html（见 ``mail_templates.py``，table + 行内样式）。
两个 part 用 ``multipart/alternative`` 装，客户端自己挑。
"""
from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from app.core.config import settings

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 15


def smtp_configured() -> bool:
    """是否配了发信服务器。"""
    return bool((settings.SMTP_HOST or "").strip())


def _send_sync(
    to: str, subject: str, body: str, html_body: str | None = None
) -> tuple[bool, str]:
    msg = build_message(to, subject, body, html_body)

    server = None
    try:
        if settings.SMTP_SSL:
            server = smtplib.SMTP_SSL(
                settings.SMTP_HOST, settings.SMTP_PORT, timeout=TIMEOUT_SECONDS
            )
        else:
            server = smtplib.SMTP(
                settings.SMTP_HOST, settings.SMTP_PORT, timeout=TIMEOUT_SECONDS
            )
            # 465 端口一般直接 TLS，587 才需要 STARTTLS
            server.starttls()
        if settings.SMTP_USER:
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.send_message(msg)
    except Exception as exc:  # noqa: BLE001 - 发信失败不该让接口 500
        logger.warning("发送邮件失败（to=%s）：%s", to, exc)
        return False, f"邮件发送失败：{exc}"
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:  # noqa: BLE001
                pass
    return True, "已发送"


def build_message(
    to: str, subject: str, body: str, html_body: str | None = None
) -> EmailMessage:
    """拼出 multipart/alternative 邮件（纯文本 + HTML）。

    单独拆出来是为了能离线测试 MIME 结构，不用真连 SMTP。
    """
    sender = (settings.SMTP_FROM or settings.SMTP_USER or "").strip()
    display = (settings.SMTP_FROM_NAME or settings.APP_NAME or "").strip()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((display, sender)) if sender else display
    msg["To"] = to
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else None)
    # 标记为系统通知，避免被当成营销邮件/自动回复目标
    msg["Auto-Submitted"] = "auto-generated"
    msg["X-Mailer"] = f"{settings.APP_NAME} Mailer"

    msg.set_content(body, subtype="plain", charset="utf-8")
    if html_body:
        msg.add_alternative(html_body, subtype="html", charset="utf-8")
    return msg


async def send_mail(
    to: str,
    subject: str,
    body: str,
    html: str | None = None,
) -> tuple[bool, str]:
    """异步发一封邮件。

    ``body`` 是纯文本版本，``html`` 可选（给了就发 multipart/alternative）。
    返回 ``(ok, reason)``；SMTP 没配时直接 ``(False, "SMTP 未配置")``。
    """
    if not smtp_configured():
        return False, "SMTP 未配置"
    if not (to or "").strip():
        return False, "收件人为空"

    try:
        return await asyncio.to_thread(_send_sync, to.strip(), subject, body, html)
    except Exception as exc:  # noqa: BLE001 - to_thread 自身失败也兜住
        logger.warning("发送邮件异常（to=%s）：%s", to, exc)
        return False, f"邮件发送失败：{exc}"
