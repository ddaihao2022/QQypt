"""会话已读游标。

红点 = 「这个会话里还没看过的入站消息数」。它必须落库：只放前端内存/localStorage 的话，
刷新、换标签页、换设备就重置，红点又会把历史消息重复算成未读。

## 为什么用事件主键当游标，而不是时间戳

``bot_events.created_at`` 只到秒，QQ 一次推送两条时时间戳可能完全相同，
用 ``created_at > last_read_at`` 会漏算（或者把并发的另一条一起放过去）。
``id`` 是自增主键，严格单调：同一条消息既不会被重复计入，也不会被跳过。

## 一行 = 一个（机器人 + 场景 + 目标）的游标

和 ``send_logs`` / ``bot_events`` 一样按 ``scene + target`` 归会话，
群聊 target 是 group_openid、单聊是 user_openid、频道是 channel_id。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint

from app.db.base import Base


class ConversationRead(Base):
    """某个会话被读到了哪条事件。"""

    __tablename__ = "conversation_reads"
    __table_args__ = (
        # 一个会话只能有一行；mark-read 靠它做 ON CONFLICT 原子 upsert
        UniqueConstraint("bot_id", "scene", "target", name="uq_conversation_read"),
        # 列表接口每次都按 bot_id 一次取全量游标（一个机器人几十行，够小）
        Index("ix_conversation_reads_bot", "bot_id"),
    )

    id = Column(Integer, primary_key=True)
    bot_id = Column(Integer, ForeignKey("bots.id", ondelete="CASCADE"), nullable=False)
    scene = Column(String(16), nullable=False, default="group")  # group / c2c / channel
    target = Column(String(256), nullable=False)

    #: 已读到的 ``bot_events.id``；0 表示这个会话一条都没算读过
    last_read_event_id = Column(Integer, nullable=False, default=0)
    last_read_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
