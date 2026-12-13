"""用户自定义在线函数。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, Boolean

from app.db.base import Base


class UserFunction(Base):
    """用户在后台写的 handle(ctx) 函数，绑定到某个机器人。"""

    __tablename__ = "user_functions"

    id = Column(Integer, primary_key=True, index=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)

    name = Column(String(120), nullable=False)
    description = Column(String(500), nullable=True)
    code = Column(Text, nullable=False)

    # 触发条件：{"commands": ["/weather"], "keywords": ["天气"], "all_messages": false}
    triggers = Column(Text, default="{}")
    # 传给函数的私有配置（JSON），避免把密钥硬编码进代码
    config_json = Column(Text, default="{}")

    enabled = Column(Boolean, default=True)
    priority = Column(Integer, default=0)
    timeout_ms = Column(Integer, default=5000)

    run_count = Column(Integer, default=0)
    last_error = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
