"""消息预设：把键盘、Markdown、图文卡片的 JSON 存成可复用的模板。

没有它的话，用户要用按钮就得手写一坨 keyboard JSON，体验劝退。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text

from app.db.base import Base


class MessagePreset(Base):
    __tablename__ = "message_presets"

    id = Column(Integer, primary_key=True, index=True)
    # 为空表示平台内置（所有人可见、不可改）
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)

    # keyboard / markdown / card
    kind = Column(String(16), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    description = Column(String(200), nullable=True)

    # 直接就是可以塞进 extra_json 的那段内容，例如
    #   keyboard: {"keyboard": {...}}
    #   card:     {"card": {"type":"tuwen","content":{...}}}
    payload = Column(Text, nullable=False, default="{}")

    builtin = Column(Boolean, default=False, index=True)
    use_count = Column(Integer, default=0)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
