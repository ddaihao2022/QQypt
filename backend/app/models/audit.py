"""登录日志与机器人资料历史。

审计日志复用已有的 ``GlobalLog``（models/admin.py），这里只补两张缺的表。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String, Text

from app.db.base import Base


class LoginLog(Base):
    """每次登录尝试都记一条，失败也记（排查「为什么登不上」）。"""

    __tablename__ = "login_logs"
    __table_args__ = (
        Index("ix_login_logs_created", "created_at"),
        # 按用户查历史（后台排查「这个人为什么登不上」）。
        # 它同时覆盖了「只按 username 过滤」的场景，所以不再单独给 username 建索引。
        Index("ix_login_logs_user_created", "username", "created_at"),
        # 时间序列归档用：BRIN 极省空间
        Index("ix_login_logs_created_brin", "created_at", postgresql_using="brin"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    username = Column(String(50), nullable=False)

    ip = Column(String(64), nullable=True)
    user_agent = Column(String(300), nullable=True)

    success = Column(Boolean, default=True)
    reason = Column(String(120), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class BotProfileHistory(Base):
    """机器人资料变更历史：名字 / 头像 / 状态变了就留一条。"""

    __tablename__ = "bot_profile_history"
    __table_args__ = (Index("ix_profile_history_bot", "bot_id", "created_at"),)

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)

    name = Column(String(100), nullable=True)
    avatar = Column(String(500), nullable=True)
    appid = Column(String(100), nullable=True)
    status = Column(String(16), nullable=True)

    # bind / verify / update / admin
    source = Column(String(32), default="verify")
    changed_by = Column(Integer, nullable=True)
    note = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
