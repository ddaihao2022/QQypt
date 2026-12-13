"""密码重置令牌。

只存 ``sha256(token)`` 的十六进制摘要，库被拖走也换不出可用的重置链接。
一个用户同一时刻只应有一条未使用记录，发新链接时把旧的统统置为已用。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String

from app.db.base import Base

# 链接有效期 30 分钟
RESET_TOKEN_TTL_MINUTES = 30


def hash_reset_token(token: str) -> str:
    """令牌摘要：同样的明文永远得到同样的 64 位十六进制串。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def default_expires_at() -> datetime:
    return datetime.utcnow() + timedelta(minutes=RESET_TOKEN_TTL_MINUTES)


class PasswordReset(Base):
    __tablename__ = "password_resets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash = Column(String(64), unique=True, index=True, nullable=False)
    expires_at = Column(DateTime, default=default_expires_at, nullable=False)
    used_at = Column(DateTime, nullable=True)
    requested_ip = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
