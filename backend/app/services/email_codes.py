"""邮箱验证码：签发、发信、校验。

三处用途共用一套逻辑（``register`` / ``bind`` / ``reset``），差别只有邮件文案。

安全约定
--------
* 6 位数字，**只存 sha256(明文 + 邮箱 + 用途)**，库被拖走也拿不到码；
* 一次性：校验通过立刻写 ``consumed_at``；重新签发会把旧码全部作废；
* 限次：错 ``EMAIL_CODE_MAX_ATTEMPTS`` 次作废，防止 6 位空间被枚举；
* 限频：同邮箱 / 同 IP 每小时各 ``EMAIL_CODE_HOURLY_LIMIT`` 封，重发间隔
  ``EMAIL_CODE_RESEND_SECONDS`` 秒；
* 校验用 ``hmac.compare_digest``，不给出「是码错了还是过期了」的细节差异太大，
  但对外文案统一为「验证码无效或已过期」。
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.email_code import EmailCode
from app.services import mail_templates
from app.services.mailer import send_mail, smtp_configured

logger = logging.getLogger(__name__)

PURPOSES = ("register", "bind", "reset")

ACTIONS = {
    "register": "注册账号",
    "bind": "为账号绑定邮箱",
    "reset": "重置登录密码",
}


def _site_url() -> str:
    base = (settings.FRONTEND_BASE_URL or settings.PUBLIC_BASE_URL or "").strip()
    return base.rstrip("/")


def normalize(email: str | None) -> str:
    return (email or "").strip().lower()


def _hash(code: str, email: str, purpose: str) -> str:
    return hashlib.sha256(f"{code}:{email}:{purpose}".encode("utf-8")).hexdigest()


async def _recent_count(db: AsyncSession, column, value: str, since: datetime) -> int:
    total = await db.scalar(
        select(func.count(EmailCode.id)).where(column == value, EmailCode.created_at >= since)
    )
    return int(total or 0)


async def issue(
    db: AsyncSession,
    email: str,
    purpose: str,
    *,
    user_id: int | None = None,
    ip: str | None = None,
) -> tuple[bool, str, str | None]:
    """签发并发送验证码。

    返回 ``(ok, message, code)``；``code`` 只在「SMTP 没配且 DEBUG」时回给调用方，
    方便本地自测，生产永远为 None。
    """
    email = normalize(email)
    purpose = (purpose or "").strip().lower()
    if purpose not in PURPOSES:
        return False, "验证码用途不合法", None

    now = datetime.utcnow()
    hour_ago = now - timedelta(hours=1)
    if await _recent_count(db, EmailCode.email, email, hour_ago) >= settings.EMAIL_CODE_HOURLY_LIMIT:
        return False, "该邮箱发送太频繁，请稍后再试", None
    if ip and await _recent_count(db, EmailCode.ip, ip, hour_ago) >= settings.EMAIL_CODE_HOURLY_LIMIT:
        return False, "请求过于频繁，请稍后再试", None

    last = (
        await db.execute(
            select(EmailCode)
            .where(EmailCode.email == email, EmailCode.purpose == purpose)
            .order_by(EmailCode.id.desc())
            .limit(1)
        )
    ).scalars().first()
    if last is not None and last.created_at is not None:
        elapsed = (now - last.created_at).total_seconds()
        if elapsed < settings.EMAIL_CODE_RESEND_SECONDS:
            wait = int(settings.EMAIL_CODE_RESEND_SECONDS - elapsed)
            return False, f"请 {wait} 秒后再获取验证码", None

    # 旧码作废：只保留最后签发的那一个有效
    await db.execute(
        update(EmailCode)
        .where(
            EmailCode.email == email,
            EmailCode.purpose == purpose,
            EmailCode.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )

    code = f"{secrets.randbelow(1_000_000):06d}"
    row = EmailCode(
        email=email,
        purpose=purpose,
        code_hash=_hash(code, email, purpose),
        user_id=user_id,
        ip=(ip or None),
        attempts=0,
        expires_at=now + timedelta(minutes=settings.EMAIL_CODE_TTL_MINUTES),
        created_at=now,
    )
    db.add(row)
    await db.commit()

    action = ACTIONS[purpose]
    mail = mail_templates.render_code_email(
        app=settings.APP_NAME,
        email=email,
        code=code,
        action=action,
        ttl_minutes=settings.EMAIL_CODE_TTL_MINUTES,
        site_url=_site_url(),
    )

    debug_code: str | None = None
    if smtp_configured():
        ok, reason = await send_mail(email, mail.subject, mail.text, mail.html)
        if not ok:
            logger.warning("验证码邮件未发出（%s/%s）：%s", email, purpose, reason)
            return False, "邮件发送失败，请稍后重试", None
    elif settings.DEBUG:
        # 本地自测：没有 SMTP 就把码回给调用方
        debug_code = code
        logger.info("SMTP 未配置，验证码直接返回（debug）：%s %s", email, code)
    else:
        logger.error("SMTP 未配置，验证码无法送达（%s/%s）", email, purpose)
        return False, "邮件服务未配置，请联系管理员", None

    return True, "验证码已发送", debug_code


async def verify_and_consume(
    db: AsyncSession, email: str, purpose: str, code: str
) -> tuple[bool, str]:
    """校验验证码并消费掉。失败会用统一文案，避免探测。"""
    email = normalize(email)
    purpose = (purpose or "").strip().lower()
    code = (code or "").strip()
    if not code:
        return False, "请输入邮箱验证码"

    row = (
        await db.execute(
            select(EmailCode)
            .where(
                EmailCode.email == email,
                EmailCode.purpose == purpose,
                EmailCode.consumed_at.is_(None),
            )
            .order_by(EmailCode.id.desc())
            .limit(1)
        )
    ).scalars().first()

    if row is None:
        return False, "验证码无效或已过期"
    now = datetime.utcnow()
    if row.expires_at is not None and row.expires_at < now:
        return False, "验证码无效或已过期"
    if (row.attempts or 0) >= settings.EMAIL_CODE_MAX_ATTEMPTS:
        row.consumed_at = now
        await db.commit()
        return False, "验证码错误次数过多，请重新获取"

    expected = _hash(code, email, purpose)
    if not hmac.compare_digest(expected, row.code_hash or ""):
        row.attempts = (row.attempts or 0) + 1
        await db.commit()
        return False, "验证码无效或已过期"

    row.consumed_at = now
    await db.commit()
    return True, "ok"
