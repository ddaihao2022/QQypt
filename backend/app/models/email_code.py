"""邮箱验证码。

用途有三处，共用一张表：

- ``register``：注册前必须验证邮箱，验证过的地址才允许建号；
- ``bind``：老账号补绑邮箱（不验证就等于没绑）；
- ``reset``：找回密码的备用通道（主流程仍是邮件里的重置链接）。

设计取舍
--------
* **只存哈希**：和密码一个思路，库被拖走也不能拿到验证码；
* **一次性**：用完写 ``consumed_at``，重发会把旧码全部作废；
* **限次**：错太多次直接作废，防止 6 位数字被暴力枚举；
* **限频**：同邮箱/同 IP 每小时有上限，避免被当短信轰炸器。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String

from app.db.base import Base


class EmailCode(Base):
    __tablename__ = "email_codes"
    __table_args__ = (
        Index("ix_email_codes_email_purpose", "email", "purpose", "created_at"),
        Index("ix_email_codes_ip_created", "ip", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    email = Column(String(120), nullable=False)
    #: register / bind / reset
    purpose = Column(String(16), nullable=False)
    #: sha256(code + email + purpose)，明文只在邮件里
    code_hash = Column(String(128), nullable=False)

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    ip = Column(String(64), nullable=True)

    attempts = Column(Integer, default=0, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    consumed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
